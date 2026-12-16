"""Learning from reviewer corrections: a person's answer on one deduction line settles the next ones
worded the same way (docs/decisions.md, "Learning from reviewer corrections").

Analogy: a new AP clerk's notebook. The first time a retailer writes "CATALINA" the clerk asks; after a
second person confirms it means a coupon charge, the clerk stops asking. If two people disagree, the clerk
keeps asking. Nothing here retrains the reader: corrections live in a memory beside it, every entry is a
person's answer, and any entry can be traced to who gave it.

The route for one line, in order:
  memory   the line's wording matches remembered corrections that all name one category, confirmed by
           at least `confirmations` people: that category is accepted.
  blocked  matching corrections disagree: a person decides, whatever the reader thinks.
  reader   Naive Bayes is at least `margin` sure: its answer is accepted.
  person   otherwise a person decides, and the answer is remembered.

The thresholds were chosen on the first unseen set (the development set) and frozen before the second
unseen set was read once (scripts/learn_corrections.py).
"""

from __future__ import annotations

import random
import re
from collections import Counter
from dataclasses import dataclass, field

from cpgos.codes.baselines import CharNaiveBayes
from cpgos.codes.data import CATEGORIES, Example

RULE_VERSION = "corrections-1.0.0"
MARGIN = 0.5          # reader accepted at or above this Naive Bayes margin (chosen on the development set)
SIMILARITY = 0.5      # character 3-gram Jaccard for "worded the same way" (chosen on the development set)
CONFIRMATIONS = 2     # agreeing corrections before memory accepts on its own (chosen on the development set)

_AFFIX = re.compile(r"\b(inv|np|po|str|wk|cs|cse)\b")


def wording(text: str) -> str:
    """The reason words only: no PO, invoice, store, week, date or case-count noise, any case."""
    t = re.sub(r"[^a-z& ]", " ", text.lower())
    t = _AFFIX.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _grams(s: str, n: int = 3) -> frozenset[str]:
    s = f" {s} "
    return frozenset(s[i:i + n] for i in range(len(s) - n + 1))


def similarity(a: str, b: str) -> float:
    A, B = _grams(a), _grams(b)
    return len(A & B) / len(A | B) if A and B else 0.0


@dataclass
class Correction:
    wording: str
    category: str
    reviewer: str


@dataclass
class Decision:
    route: str               # memory | reader | person | blocked
    category: str | None     # None until a person answers
    reason: str


@dataclass
class CorrectionMemory:
    similarity: float = SIMILARITY
    confirmations: int = CONFIRMATIONS
    entries: list[Correction] = field(default_factory=list)

    def add(self, text: str, category: str, reviewer: str) -> None:
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category!r}")
        if not reviewer or not reviewer.strip():
            raise ValueError("a reviewer name is required: every correction is attributed")
        self.entries.append(Correction(wording(text), category, reviewer.strip()))

    def votes(self, text: str) -> Counter:
        w = wording(text)
        return Counter(c.category for c in self.entries if similarity(w, c.wording) >= self.similarity)


@dataclass
class Router:
    reader: CharNaiveBayes
    memory: CorrectionMemory
    margin: float = MARGIN
    learn: bool = True

    def decide(self, text: str) -> Decision:
        if self.learn:
            v = self.memory.votes(text)
            if len(v) > 1:
                return Decision("blocked", None, "people disagreed on this wording: " +
                                ", ".join(f"{c} x{n}" for c, n in v.most_common()))
            if v:
                cat, n = v.most_common(1)[0]
                if n >= self.memory.confirmations:
                    return Decision("memory", cat, f"{n} people answered {cat} for this wording")
        if self.reader.margin(text) >= self.margin:
            return Decision("reader", self.reader.predict(text), "reader sure enough")
        return Decision("person", None, "reader unsure and no confirmed correction")


def simulate(router: Router, stream: list[Example], reviewer_error: float = 0.0, seed: int = 0) -> list[dict]:
    """Play a stream of lines through the router in order. A person answers every line sent to them (wrong with
    probability reviewer_error, seeded), and the answer is remembered when the router learns."""
    rng = random.Random(seed)
    out = []
    for i, e in enumerate(stream):
        d = router.decide(e.text)
        if d.route in ("person", "blocked"):
            wrong = rng.random() < reviewer_error
            ans = rng.choice([c for c in CATEGORIES if c != e.category]) if wrong else e.category
            if router.learn:
                router.memory.add(e.text, ans, f"reviewer-{i % 3}")
            out.append({"i": i, "route": d.route, "answer": ans, "right": ans == e.category, "family": e.family})
        else:
            out.append({"i": i, "route": d.route, "answer": d.category, "right": d.category == e.category,
                        "family": e.family})
    return out


def summarize(rows: list[dict]) -> dict:
    """Review rate and wrong answers accepted with no person looking, the two numbers that matter."""
    n = len(rows)
    people = sum(r["route"] in ("person", "blocked") for r in rows)
    auto_wrong = sum(not r["right"] for r in rows if r["route"] in ("memory", "reader"))
    return {"lines": n, "sent_to_people": people, "review_rate": round(people / n, 4) if n else None,
            "accepted_wrong": auto_wrong, "accepted_wrong_rate": round(auto_wrong / n, 4) if n else None,
            "by_route": dict(Counter(r["route"] for r in rows))}
