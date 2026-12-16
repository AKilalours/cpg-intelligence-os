"""Bank files in BAI2, the layout most US banks use for a day's account activity (docs/decisions.md, "Cash from
the bank, remittance from email").

A BAI2 file is comma-separated records, each ending in "/". A record that does not fit on one line continues on
"88" lines. One file holds groups (one per as-of date), each group holds accounts, each account holds detail credits:

    01,CPGBANK,BRANDCO,141201,0800,1,,,2/        file header: sender, receiver, created, file id
    02,BRANDCO,CPGBANK,1,141201,,USD,2/          group header: as-of date, currency
    03,000123456789,USD,100,812856,1,/           account: number, then summary (100 = total credits, count)
    16,165,812856,Z,BR0001,ACH00600039,KeHE      one credit: type, amount, funds type, bank ref, payer ref, text
    49,1625712,3/                                account trailer: control total, record count
    98,1625712,1,5/                              group trailer: control total, accounts, record count
    99,1625712,1,7/                              file trailer: control total, groups, record count

Amounts are cents with no decimal point: 812856 is $8,128.56. The text of a 16 record runs to the end of the
record and names who sent the money.

Contract `bai2`, version 1.0.0:
- a control total or record count that disagrees at any level, a record out of order, an amount that is not a
  whole number of cents, a date that does not parse, or a file with no trailer rejects the whole file: nothing loads;
- a credit whose payer is not on file is kept and held for a person; it never becomes a payment by itself;
- a file already loaded (same sha256), or a bank reference already on file, is not loaded twice.
Only credit details are read (type codes 100 to 399); debits are counted in the totals and otherwise skipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

CONTRACT, CONTRACT_VERSION = "bai2", "1.0.0"


class Rejected(Exception):
    """The whole file is refused; nothing was loaded."""


@dataclass(frozen=True)
class Credit:
    type_code: str
    amount: Decimal
    bank_reference: str
    payment_reference: str
    originator: str
    value_date: date
    currency: str
    account: str


def _cents(v: Decimal) -> str:
    c = v * 100
    if c != c.to_integral_value():
        raise ValueError(f"{v} is not a whole number of cents")
    return str(int(c))


def _amount(s: str, where: str) -> int:
    s = s.strip()
    sign = -1 if s.startswith("-") else 1
    digits = s.lstrip("+-")
    if not digits.isdigit():
        raise Rejected(f"{where}: amount {s!r} is not a whole number of cents")
    return sign * int(digits)


def _date(s: str, where: str) -> date:
    try:
        return datetime.strptime(s.strip(), "%y%m%d").date()
    except ValueError as e:
        raise Rejected(f"{where}: date {s!r} is not YYMMDD") from e


# ---------- writing (used to turn simulated payments into a bank file, and by the tests) ----------

def write(credits: list[dict], as_of: date, account: str = "000123456789", sender: str = "CPGBANK",
          receiver: str = "BRANDCO", currency: str = "USD") -> str:
    """credits: dicts with type_code, amount (Decimal), bank_reference, payment_reference, originator, and an
    optional value_date (default as_of). One group is written per value date, oldest first."""
    by_day: dict[date, list[dict]] = {}
    for c in credits:
        by_day.setdefault(c.get("value_date") or as_of, []).append(c)
    out = [f"01,{sender},{receiver},{as_of.strftime('%y%m%d')},0800,1,,,2/"]
    file_total = 0
    for day in sorted(by_day):
        cs = by_day[day]
        detail = [f"16,{c['type_code']},{_cents(c['amount'])},Z,{c['bank_reference']},{c['payment_reference']},"
                  f"{c['originator']}" for c in cs]
        total = sum(int(_cents(c["amount"])) for c in cs)
        acct = [f"03,{account},{currency},100,{total},{len(cs)},/"] + detail
        acct_total = total * 2                               # the summary amount and every detail amount
        acct.append(f"49,{acct_total},{len(acct) + 1}/")
        group = [f"02,{receiver},{sender},1,{day.strftime('%y%m%d')},,{currency},2/"] + acct
        group.append(f"98,{acct_total},1,{len(group) + 1}/")
        out += group
        file_total += acct_total
    out.append(f"99,{file_total},{len(by_day)},{len(out) + 1}/")
    return "\n".join(out) + "\n"


# ---------- reading ----------

def _records(text: str) -> list[tuple[int, str, list[str]]]:
    """(line number, record code, fields), with 88 continuations joined onto the record they continue.
    _PHYSICAL[line number] counts the lines each record took, because trailers count lines, 88s included."""
    recs: list[tuple[int, str, list[str]]] = []
    _PHYSICAL.clear()
    for n, raw in enumerate(text.splitlines(), start=1):
        raw = raw.rstrip()
        if not raw:
            continue
        code, _, rest = raw.partition(",")
        if code == "88":
            if not recs:
                raise Rejected(f"line {n}: a continuation before any record")
            ln, c, f = recs[-1]
            body = ",".join(f)                 # a record that ended a field ("/") resumes at a new field;
            body = body[:-1] + "," + rest if body.endswith("/") else body + rest     # otherwise text continues
            recs[-1] = (ln, c, body.split(","))
            _PHYSICAL[ln] += 1
            continue
        recs.append((n, code, rest.split(",")))
        _PHYSICAL[n] = 1
    return recs


_PHYSICAL: dict[int, int] = {}


def _lines(recs, a: int, b: int) -> int:
    return sum(_PHYSICAL[r[0]] for r in recs[a:b + 1])


def _strip(f: list[str]) -> list[str]:
    f = list(f)
    if f and f[-1].endswith("/"):
        f[-1] = f[-1][:-1]
    return f


def parse(text: str) -> list[Credit]:
    recs = _records(text)
    if not recs or recs[0][1] != "01":
        raise Rejected("the file does not start with a 01 file header")
    if recs[-1][1] != "99":
        raise Rejected("the file has no 99 file trailer")
    credits: list[Credit] = []
    file_total = groups = 0
    i = 1
    while recs[i][1] == "02":
        g_line, _, gf = recs[i]
        gf = _strip(gf)
        as_of = _date(gf[3], f"line {g_line}")
        currency = gf[5] or "USD"
        g_total = accounts = 0
        g_start = i
        i += 1
        while recs[i][1] == "03":
            a_line, _, af = recs[i]
            af = _strip(af)
            account = af[0]
            a_total = 0
            a_start = i
            for k in range(2, len(af) - 1, 4):                   # summaries: type, amount, count, funds type
                if af[k] and af[k + 1]:
                    a_total += _amount(af[k + 1], f"line {a_line}")
            i += 1
            while recs[i][1] == "16":
                d_line, _, df = recs[i]
                if len(df) < 6:
                    raise Rejected(f"line {d_line}: a 16 record needs type, amount, funds type and two references")
                type_code, amt = df[0], _amount(df[1], f"line {d_line}")
                if df[2] != "Z":
                    raise Rejected(f"line {d_line}: funds type {df[2]!r} is not read by contract {CONTRACT_VERSION}")
                a_total += amt
                bank_ref, pay_ref, text_ = df[3], df[4], ",".join(df[5:]).rstrip("/").strip()
                if type_code.isdigit() and 100 <= int(type_code) <= 399:
                    if not bank_ref or not pay_ref:
                        raise Rejected(f"line {d_line}: a credit with no bank or payer reference")
                    credits.append(Credit(type_code, (Decimal(amt) / 100).quantize(Decimal("0.01")), bank_ref, pay_ref, text_, as_of,
                                          currency, account))
                i += 1
            if recs[i][1] != "49":
                raise Rejected(f"line {recs[i][0]}: expected a 49 account trailer, found {recs[i][1]!r}")
            t_line, _, tf = recs[i]
            tf = _strip(tf)
            if _amount(tf[0], f"line {t_line}") != a_total:
                raise Rejected(f"line {t_line}: account control total {tf[0]} does not equal the records' {a_total}")
            if int(tf[1]) != _lines(recs, a_start, i):
                raise Rejected(f"line {t_line}: account record count {tf[1]} does not equal {_lines(recs, a_start, i)}")
            g_total += a_total
            accounts += 1
            i += 1
        if recs[i][1] != "98":
            raise Rejected(f"line {recs[i][0]}: expected a 98 group trailer, found {recs[i][1]!r}")
        t_line, _, tf = recs[i]
        tf = _strip(tf)
        if _amount(tf[0], f"line {t_line}") != g_total or int(tf[1]) != accounts or int(tf[2]) != _lines(recs, g_start, i):
            raise Rejected(f"line {t_line}: group trailer {','.join(tf)} does not equal the group's "
                           f"{g_total},{accounts},{_lines(recs, g_start, i)}")
        file_total += g_total
        groups += 1
        i += 1
    if recs[i][1] != "99" or i != len(recs) - 1:
        raise Rejected(f"line {recs[i][0]}: expected the 99 file trailer, found {recs[i][1]!r}")
    t_line, _, tf = recs[i]
    tf = _strip(tf)
    if _amount(tf[0], f"line {t_line}") != file_total or int(tf[1]) != groups or int(tf[2]) != _lines(recs, 0, i):
        raise Rejected(f"line {t_line}: file trailer {','.join(tf)} does not equal the file's "
                       f"{file_total},{groups},{_lines(recs, 0, i)}")
    return credits
