"""Step 6: which extracted values may skip human review. Rule: two independent readers must agree.

Analogy: a bank's four-eyes rule. A payment goes out without a manager only
when two people independently keyed the same amount. Here the "people" are
three readers that fail in different ways: OCR + rules (misreads characters),
a local vision model (confuses roles), and Claude (a stronger model, called
only when needed).

Evidence for the rule (calibration and round-1 holdout, report 8): when OCR +
rules and the local model both answer and agree, they were right on 1,067 of
1,067 holdout fields and 462 of 462 calibration fields; when they disagree,
OCR + rules was right only 3 of 19 times.

Per field:
- reader 1 and reader 2 agree                       -> accept ("two readers agree")
- both are blank, the field is optional, none of its
  labels is printed on the page, and no two model
  readers read the same unconfirmed value            -> accept as absent (absence is verified,
                                                        not assumed: versions 1.1, 1.2)
  For fields without labels (seller name) absence cannot be checked on the page, so the third
  reader is always asked first (1.2).
- otherwise ask reader 3 (Claude) for the invoice; if it agrees with one of
  the others                                         -> accept that value
- otherwise                                          -> a person decides, shown all candidates
Required fields (invoice number, invoice date, total) are never accepted as absent.
An invoice goes straight through only when every field is accepted.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from cpgos.documents import normalize as nz

POLICY_VERSION = "two-readers-1.4.0"
# 1.4: OCR is the weakest reader on some new layouts ("INV76613880" read as "involoe dunwber INV 6813080"), and
# grounding let it veto values both models read identically. When OCR cannot find the value at all and the two
# model readers printed the same invoice number, date, or amount, with no reader disagreeing, it is accepted.
# Evidence on already-scored rounds 1-4: 115 of 115 such values were correct. Never for names (round 4: the
# two models agreed on the same wrong buyer twice), and never when OCR found the value under another field's
# label (57 of 57 such agreements were wrong).
UNREADABLE_BY_OCR_KINDS = ("id", "date", "money")
# Never accepted as absent. 1.3 adds seller_name: every invoice names who issued it, so "no seller" is a reading
# failure, never an answer. Round 3 (report 20): 19 of 21 wrong acceptances were one seller ("Miller Inc") that
# no reader, Claude included, found, accepted as absent because the field has no printed label to check.
REQUIRED = ("invoice_number", "invoice_date", "total", "seller_name")


@dataclass
class Decision:
    field_name: str
    value: str | None
    status: str                  # "accepted" | "review"
    reason: str
    candidates: dict             # reader -> value


def absence_vocabulary(rules_model) -> dict[str, list[str]]:
    """Every label ever used for a field in training, including labels the learner set aside as
    ambiguous (e.g. "BALANCE_DUE", which some layouts use for the total and others for the amount due)."""
    vocab = {f: [lab for lab, _ in labs] for f, labs in rules_model.lexicon.items()}
    for item in rules_model.trained_on.get("labels_reassigned_or_dropped", []):
        if item.endswith(")") and " (" in item:
            lab, f = item[:-1].rsplit(" (", 1)
            vocab.setdefault(f, []).append(lab)
    return vocab


def unverifiable_absence(vocab: dict[str, list[str]]) -> set[str]:
    """Fields with no learned label (e.g. seller_name): their absence cannot be checked on the page,
    so the third reader must be asked before accepting it (1.2; holdout layout 10's seller)."""
    return set(nz.FIELD_TYPES) - set(vocab) - {"currency"}


def seen_by_two(*readings: dict, not_found: tuple[set[str], ...] | None = None) -> dict[str, str]:
    """Fields where two model readers independently printed the same typed value that the page scan
    could not find at all (1.2; holdout layout 12: OCR dropped the tax line, both models read 23.39).

    not_found: per reading, the fields whose value OCR could not locate anywhere on the page. A value
    OCR did find, but outside the field's labelled line, was rejected for its role, and two models
    agreeing on the wrong role (e.g. a ship-to name as the buyer) is not evidence of presence: on
    calibration that case held back 20 invoices whose answer key has no buyer. One unconfirmed
    reading is never evidence."""
    out = {}
    for f in nz.FIELD_TYPES:
        idx = [i for i, r in enumerate(readings) if r.get(f) is not None
               and (not_found is None or f in not_found[i])]
        vals = [readings[i][f] for i in idx]
        repeated = [v for v in vals if vals.count(v) >= 2]
        if repeated:
            out[f] = repeated[0]                      # field -> the value two readers printed alike
    return out


def not_found_on_page(grounded_extractions) -> set[str]:
    """Fields whose model value grounding could not locate anywhere on the page."""
    return {e.field_name for e in grounded_extractions
            if e.value is None and "not on page" in (e.signals.get("grounding") or "")}


def labels_on_page(words, vocab: dict[str, list[str]]) -> set[str]:
    """Fields whose label is printed somewhere on the page."""
    from cpgos.documents.ocr import lines
    from cpgos.documents.rules import label_pattern
    text = "\n".join(t for t, _ in lines(words))
    return {f for f, labs in vocab.items() if any(label_pattern(lab).search(text) for lab in labs)}


def needs_third_reader(r1: dict, r2: dict, printed_labels: set[str] = frozenset(),
                       seen: set[str] = frozenset(), unverifiable: set[str] = frozenset()) -> list[str]:
    """Fields the first two readers did not settle."""
    out = []
    for f in nz.FIELD_TYPES:
        a, b = r1.get(f), r2.get(f)
        if a is not None and a == b:
            continue
        if (a is None and b is None and f not in REQUIRED and f not in printed_labels and f not in seen
                and f not in unverifiable):
            continue
        out.append(f)
    return out


def decide(r1: dict, r2: dict, r3: dict | None = None, printed_labels: set[str] = frozenset(),
           seen: dict[str, str] | set[str] = frozenset(), unverifiable: set[str] = frozenset()) -> list[Decision]:
    """seen: field -> value two model readers read alike that the page scan could not find (see seen_by_two).
    Such a field is never accepted as absent (1.2); an id, date, or amount is accepted with that value (1.4)."""
    out = []
    for f in nz.FIELD_TYPES:
        a, b = r1.get(f), r2.get(f)
        c = r3.get(f) if r3 is not None else None
        # "hosted_model", not a vendor name (CLAUDE.md): this dict is stored as field_decision.candidates
        # and returned by the API verbatim.
        cands = {k: v for k, v in (("rules", a), ("local_model", b), ("hosted_model", c)) if v is not None}
        if a is not None and a == b:
            out.append(Decision(f, a, "accepted", "two readers agree", cands))
        elif not cands and isinstance(seen, dict) and f in seen and nz.FIELD_TYPES[f] in UNREADABLE_BY_OCR_KINDS:
            out.append(Decision(f, seen[f], "accepted", "two models read the same value; OCR could not read it",
                                {"models": seen[f]}))
        elif (a is None and b is None and f not in REQUIRED and (r3 is None or c is None)
              and f not in printed_labels and f not in seen and not (f in unverifiable and r3 is None)):
            out.append(Decision(f, None, "accepted", "absent: no value and no label for it on the page", cands))
        elif c is not None and c in (a, b):
            out.append(Decision(f, c, "accepted", "third reader agrees with one of two", cands))
        else:
            reason = ("required field not found" if not cands and f in REQUIRED else
                      "two readers saw a value the page scan could not confirm" if not cands and f in seen else
                      "absence cannot be checked without a third reader" if not cands and f in unverifiable else
                      "label printed but no value read" if not cands and f in printed_labels else
                      "readers disagree" if len(set(cands.values())) > 1 else
                      "only one reader found it" if cands else "no reader found it")
            out.append(Decision(f, None, "review", reason, cands))
    return out


def summarize(decisions_by_doc: dict[int, list[Decision]], gold: dict[int, dict] | None = None) -> dict:
    """Straight-through rate, review load, and (with an answer key) the precision of accepted values."""
    fields, accepted = Counter(), Counter()
    stp = 0
    for sid, ds in decisions_by_doc.items():
        stp += all(d.status == "accepted" for d in ds)
        for d in ds:
            fields[d.status] += 1
            fields[f"{d.status}: {d.reason}"] += 1
            if gold is not None and d.status == "accepted":
                g = gold.get(sid, {}).get(d.field_name)
                ok = d.value == g
                accepted["correct" if ok else "wrong"] += 1
                accepted[f"{'correct' if ok else 'wrong'}: {d.reason}"] += 1
    from cpgos.finance.evaluate import rate
    n_docs = len(decisions_by_doc)
    out = {"invoices": n_docs, "straight_through": rate(stp, n_docs),
           "fields": dict(fields), "review_fields_per_invoice": round(fields["review"] / n_docs, 2) if n_docs else None}
    if gold is not None:
        n_acc = accepted["correct"] + accepted["wrong"]
        out["accepted_correct"] = rate(accepted["correct"], n_acc)
        out["accepted_by_reason"] = {k: v for k, v in accepted.items() if ":" in k}
        # Two numbers instead of one: an invoice that does not print a required field (FATURA layouts 4 and 50
        # have no invoice number, layout 39 no total or seller) must go to a person, and doing so is a success.
        complete = {sid for sid in decisions_by_doc if all(gold.get(sid, {}).get(f) is not None for f in REQUIRED)}
        thru = {sid for sid, ds in decisions_by_doc.items() if all(d.status == "accepted" for d in ds)}
        out["straight_through_complete_invoices"] = rate(len(thru & complete), len(complete))
        out["incomplete_invoices_sent_to_a_person"] = rate(len(set(decisions_by_doc) - complete - thru),
                                                           len(set(decisions_by_doc) - complete))
    return out


# ---------- replayable inputs (fix 4) ----------

def inputs_of(r1: dict, r2: dict, r3: dict | None, printed_labels: set[str], seen: dict | set,
              unverifiable: set[str]) -> dict:
    """Everything decide() reads, as plain JSON, so the rule can be replayed later on exactly this."""
    return {"rules": dict(r1), "local_model": dict(r2), "claude": None if r3 is None else dict(r3),
            "printed_labels": sorted(printed_labels),
            "seen": dict(seen) if isinstance(seen, dict) else sorted(seen),
            "unverifiable": sorted(unverifiable)}


def decide_from(inputs: dict) -> list[Decision]:
    """The current rule, replayed on stored inputs."""
    seen = inputs.get("seen") or {}
    return decide(inputs.get("rules") or {}, inputs.get("local_model") or {}, inputs.get("claude"),
                  set(inputs.get("printed_labels") or ()), seen if isinstance(seen, dict) else set(seen),
                  set(inputs.get("unverifiable") or ()))
