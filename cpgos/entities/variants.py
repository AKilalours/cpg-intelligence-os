"""Deterministic, disclosed name/code variants for entity reconciliation (docs/decisions.md 129).

Mirrors cpgos/finance/evidence.py's overlay style: which op applies, and with what randomness that op
itself needs, both come from `draw(seed, kind, key)` -- a hash of the seed and a business key, never an
unseeded RNG -- so a reviewer can regenerate the exact held-out set from the seed alone (cpgos/finance
/evidence.py's own docstring: "a photocopy, never the original"). These are noise sources this
project's real data never produces on its own, the same gap decision 125 closed for invoice references:
a retailer or distributor name is rarely written identically twice across systems (an abbreviation, a
legal suffix added or dropped, word order), and a SKU or item code is misread the way any printed code
is (one digit, a dropped separator, a case change).
"""

from __future__ import annotations

from cpgos.finance.evidence import draw

NAME_OPS = ("typo", "drop_suffix", "add_suffix", "abbreviate", "swap_word_order", "truncate_word", "case_change")
CODE_OPS = ("typo", "transpose", "drop_separator", "case_change", "truncate_char", "duplicate_char")

LEGAL_SUFFIXES = ["Inc", "Inc.", "LLC", "Corp", "Corp.", "Corporation", "Co", "Co.", "Ltd", "Company"]

ABBREVIATIONS = {
    "Corporation": "Corp", "Incorporated": "Inc", "Company": "Co", "Wholesale": "Whsl",
    "Stores": "Strs", "Supercenter": "Supctr", "Supermarkets": "Mkts", "Pharmacy": "Pharm",
    "Distribution": "Dist", "Logistics": "Log", "Foods": "Fds", "Grocery": "Gro",
    "Wholesalers": "Whlsrs", "Brothers": "Bros", "Holdings": "Hldgs", "Boots": "Bts",
    "Alliance": "All", "Markets": "Mkts", "Market": "Mkt", "Club": "Clb", "Natural": "Nat",
}

_ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def _typo(s: str, u: float) -> str:
    if not s:
        return s
    i = min(int(u * len(s)), len(s) - 1)
    ch = s[i]
    if not ch.isalnum():
        i = max(0, i - 1)
        ch = s[i]
    pool = "0123456789" if ch.isdigit() else _ALPHABET
    repl = pool[int((u * 97) % len(pool))]
    if repl == ch.lower():
        repl = pool[(pool.index(repl) + 1) % len(pool)]
    return s[:i] + (repl.upper() if ch.isupper() else repl) + s[i + 1:]


def _transpose(s: str, u: float) -> str:
    if len(s) < 2:
        return s
    i = min(int(u * (len(s) - 1)), len(s) - 2)
    return s[:i] + s[i + 1] + s[i] + s[i + 2:]


def _drop_suffix(name: str) -> str:
    for suf in sorted(LEGAL_SUFFIXES, key=len, reverse=True):
        if name.endswith(" " + suf):
            return name[: -(len(suf) + 1)]
    return name


def _add_suffix(name: str, u: float) -> str:
    base = _drop_suffix(name)
    suf = LEGAL_SUFFIXES[int(u * len(LEGAL_SUFFIXES)) % len(LEGAL_SUFFIXES)]
    return f"{base} {suf}"


def _abbreviate(name: str) -> str:
    words = name.split(" ")
    for i, w in enumerate(words):
        key = w.strip(".,")
        if key in ABBREVIATIONS:
            words[i] = ABBREVIATIONS[key]
            return " ".join(words)
    return name


def _swap_word_order(name: str) -> str:
    words = name.split(" ")
    if len(words) < 2:
        return name
    words[0], words[1] = words[1], words[0]
    return " ".join(words)


def _truncate_word(name: str) -> str:
    words = name.split(" ")
    return " ".join(words[:-1]) if len(words) > 1 else name


def _case_change(s: str) -> str:
    return s.upper() if s != s.upper() else s.lower()


def _drop_separator(code: str) -> str:
    i = code.find("_")
    return code[:i] + code[i + 1:] if i >= 0 else code


def _truncate_char(s: str) -> str:
    return s[:-1] if len(s) > 1 else s


def _duplicate_char(s: str, u: float) -> str:
    if not s:
        return s
    i = min(int(u * len(s)), len(s) - 1)
    return s[: i + 1] + s[i] + s[i + 1:]


NAME_FN = {
    "typo": _typo, "drop_suffix": lambda s, u: _drop_suffix(s), "add_suffix": _add_suffix,
    "abbreviate": lambda s, u: _abbreviate(s), "swap_word_order": lambda s, u: _swap_word_order(s),
    "truncate_word": lambda s, u: _truncate_word(s), "case_change": lambda s, u: _case_change(s),
}
CODE_FN = {
    "typo": _typo, "transpose": _transpose, "drop_separator": lambda s, u: _drop_separator(s),
    "case_change": lambda s, u: _case_change(s), "truncate_char": lambda s, u: _truncate_char(s),
    "duplicate_char": _duplicate_char,
}


def _variant(canonical: str, seed: int, index: int, ops: tuple[str, ...], fns: dict) -> tuple[str, str]:
    op = ops[int(draw(seed, "entity_op", f"{canonical}|{index}") * len(ops))]
    u = draw(seed, "entity_val", f"{canonical}|{index}|{op}")
    out = fns[op](canonical, u)
    if out == canonical:            # some ops are no-ops on some inputs (no suffix to drop, one word only)
        out = fns["typo"](canonical, u)
        op = "typo"
    return out, op


def name_variant(canonical: str, seed: int, index: int) -> tuple[str, str]:
    """One deterministic variant of a retailer/distributor name, and which op produced it."""
    return _variant(canonical, seed, index, NAME_OPS, NAME_FN)


def code_variant(canonical: str, seed: int, index: int) -> tuple[str, str]:
    """One deterministic variant of a product/SKU code, and which op produced it."""
    return _variant(canonical, seed, index, CODE_OPS, CODE_FN)
