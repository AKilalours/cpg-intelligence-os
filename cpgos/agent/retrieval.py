"""Evidence retrieval: find the record that decides a claim by searching text, not by joining on a key
the claim might not have.

Analogy: today's investigator (cpgos/agent/investigate.py) is a clerk who already knows which filing
cabinet drawer holds the answer, because the claim gave a clean store number and SKU. This module is
the clerk search instead: read the claim's own words (what little it says), and search every drawer's
contents for the page that looks like it decides this claim, ranked, with the words that made it match.

Built only from what cpgos_agent can see (docs/phase3_agent.md): the damaged `observed.*` views, never
the undamaged originals and never eval.*. The rule for the metric this is scored against is written
first, in docs/decisions.md (123).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

import psycopg
from psycopg.rows import dict_row

from cpgos.agent.tools import PRICE_DROP, PRIOR_WEEKS, price_drop_weeks
from cpgos.llm import embeddings

RETRIEVAL_VERSION = "retrieval-1.0.0"
TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Card:
    """One searchable record. `key` identifies it for gold-matching (cpgos/agent/evidence_gold.py);
    never shown to the model or the UI, only used to score hit rate."""
    kind: str                         # "promotion" | "pos" | "claim" | "invoice" | "term"
    key: tuple
    text: str
    meta: dict = field(default_factory=dict)


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


# ---------- corpus ----------

def build_corpus(conn: psycopg.Connection, partner_id: int) -> list[Card]:
    """Every card a supplier's own investigator could search for this partner. Read as cpgos_agent.

    POS/shelf-price cards are scoped to the SKUs a claim has actually been made about (every store for
    each such SKU, so the missing-store search still has every real candidate) rather than the whole
    catalogue: a catalogue has thousands of SKUs no claim ever mentions, and a card for every one of
    them would only slow retrieval down, never help it.
    """
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")

        def rows(sql: str, params: tuple = ()) -> list[dict]:
            # A fresh cursor every call: iterating one cursor's result while another query runs on the
            # same cursor (e.g. a lookup per row of an outer loop) silently truncates the outer result
            # to whatever the client had already buffered (found while debugging 1040 invoices to 1 card).
            return conn.cursor(row_factory=dict_row).execute(sql, params).fetchall()

        cards: list[Card] = []

        for r in rows(
                """SELECT p.promotion_id, p.store_id, s.external_code AS store, ps.sku_id, pr.sku_code AS sku,
                          p.start_date, p.end_date, p.allowance_per_unit
                   FROM observed.promotion p JOIN observed.promotion_sku ps USING (promotion_id)
                        JOIN product pr USING (sku_id) JOIN store s ON s.store_id = p.store_id
                   WHERE p.partner_id = %s ORDER BY p.promotion_id""", (partner_id,)):
            cards.append(Card("promotion", ("promotion", r["promotion_id"]),
                              f"Promotion on file: store {r['store']} (store_id {r['store_id']}), "
                              f"SKU {r['sku']} (sku_id {r['sku_id']}), {r['start_date']} to "
                              f"{r['end_date']}, allowance ${r['allowance_per_unit']}/unit (scan back).",
                              {"store_id": r["store_id"], "sku_id": r["sku_id"], "start": r["start_date"],
                               "end": r["end_date"]}))

        skus = [r["sku_id"] for r in rows(
            "SELECT DISTINCT sku_id FROM observed.deduction WHERE partner_id = %s AND sku_id IS NOT NULL", (partner_id,))]
        if skus:
            # retailer_pos_week and store belong to the retailer (there is one, in this world), not to
            # the distributor partner_id used elsewhere here: no partner filter on store itself.
            pos = rows(
                """SELECT store_id, sku_id, week_start, units FROM observed.retailer_pos_week
                   WHERE sku_id = ANY(%s) ORDER BY store_id, sku_id, week_start""", (skus,))
            prices = rows(
                """SELECT store_id, sku_id, obs_date AS week, shelf_price FROM sales_observation
                   WHERE sku_id = ANY(%s) AND granularity = 'week' AND shelf_price IS NOT NULL
                   ORDER BY store_id, sku_id, obs_date""", (skus,))
            stores = {r["store_id"]: r["external_code"] for r in rows("SELECT store_id, external_code FROM store")}
            sku_codes = {r["sku_id"]: r["sku_code"] for r in rows("SELECT sku_id, sku_code FROM product WHERE sku_id = ANY(%s)", (skus,))}
            by_week: dict[tuple, int] = {(r["store_id"], r["sku_id"], r["week_start"]): r["units"] for r in pos}
            by_price: dict[tuple, list[dict]] = {}
            for r in prices:
                by_price.setdefault((r["store_id"], r["sku_id"]), []).append({"week": r["week"], "shelf_price": r["shelf_price"]})
            for (store_id, sku_id), series in sorted(by_price.items()):
                weeks = [p["week"] for p in series]
                n_pos = sum(1 for w in weeks if (store_id, sku_id, w) in by_week)
                drops = price_drop_weeks(series, min(weeks), max(weeks))
                cards.append(Card("pos", ("pos", store_id, sku_id),
                                  f"Retailer POS and shelf price on file: store {stores.get(store_id, store_id)} "
                                  f"(store_id {store_id}), SKU {sku_codes.get(sku_id, sku_id)} (sku_id {sku_id}): "
                                  f"{n_pos} weeks of sales on file, "
                                  + (f"price at or below {int((1 - PRICE_DROP) * 100)}% off its trailing "
                                     f"{PRIOR_WEEKS}-week high (promotion-level) in weeks "
                                     + ", ".join(d["week"] for d in drops) + "."
                                     if drops else "no promotion-level price drop in the weeks on file."),
                                  {"store_id": store_id, "sku_id": sku_id, "drop_weeks": [d["week"] for d in drops]}))

        for r in rows(
                """SELECT d.deduction_id, d.claim_number, coalesce(c.code, '') AS code, d.amount, d.store_id,
                          d.sku_id, pr.sku_code AS sku, d.period_start, d.period_end, d.raw_reason
                   FROM observed.deduction d LEFT JOIN deduction_code c USING (deduction_code_id)
                        LEFT JOIN product pr ON pr.sku_id = d.sku_id
                   WHERE d.partner_id = %s ORDER BY d.claim_number""", (partner_id,)):
            where = f"store {r['store_id']} (store_id {r['store_id']})" if r["store_id"] else "no store on the claim"
            sku = f"{r['sku']} (sku_id {r['sku_id']})" if r["sku_id"] else "none"
            period = f"{r['period_start']} to {r['period_end']}" if r["period_start"] else "no period on the claim"
            cards.append(Card("claim", ("claim", r["deduction_id"]),
                              f"Earlier claim {r['claim_number']}: code {r['code']} ({r['raw_reason']}), "
                              f"${r['amount']}, {where}, SKU {sku}, period {period}.",
                              {"deduction_id": r["deduction_id"]}))

        invoices = rows(
                """SELECT i.invoice_id, i.invoice_number, s.external_code AS store, i.invoice_date, i.total_amount,
                          sh.scheduled_date, sh.delivered_date
                   FROM invoice i JOIN store s ON s.store_id = i.store_id
                        LEFT JOIN observed.shipment sh USING (invoice_id)
                   WHERE i.partner_id = %s ORDER BY i.invoice_id""", (partner_id,))
        for r in invoices:
            delivery = ("delivered on time" if sh_ontime(r) else f"delivered late ({r['scheduled_date']} to {r['delivered_date']})"
                        if r["delivered_date"] else "delivery date not on file") if r["scheduled_date"] else "no shipment record"
            shorts = rows(
                """SELECT pr.sku_code AS sku, il.quantity, rl.units_received FROM invoice_line il
                       JOIN product pr USING (sku_id) LEFT JOIN observed.receipt_line rl USING (invoice_line_id)
                   WHERE il.invoice_id = %s AND (rl.units_received IS NULL OR rl.units_received < il.quantity)""",
                (r["invoice_id"],))
            short_text = "; ".join(_short_line(s) for s in shorts) if shorts else \
                "every line received in full, as far as the receipt shows"
            cards.append(Card("invoice", ("invoice", r["invoice_id"]),
                              f"Invoice {r['invoice_number']}: store {r['store']}, {r['invoice_date']}, "
                              f"total ${r['total_amount']}, {delivery}. {short_text}.",
                              {"invoice_id": r["invoice_id"], "ref": r["invoice_number"]}))

        for r in rows("SELECT term_key, value, source FROM trade_term WHERE partner_id = %s", (partner_id,)):
            cards.append(Card("term", ("term", r["term_key"]),
                              f"Agreement term {r['term_key']}: {r['value']} (source: {r['source']}).", {}))
        return cards


def sh_ontime(r: dict) -> bool:
    return bool(r["scheduled_date"]) and bool(r["delivered_date"]) and r["delivered_date"] <= r["scheduled_date"]


def _short_line(s: dict) -> str:
    if s["units_received"] is None:
        return f"SKU {s['sku']} shipped {s['quantity']}, receipt not on file"
    return f"SKU {s['sku']} shipped {s['quantity']}, received {s['units_received']}"


def claim_query(c: dict) -> str:
    """The short free-text question a search over the corpus answers for this claim."""
    parts = [c.get("code") or "", c.get("raw_reason") or "", f"${c['amount']}" if c.get("amount") is not None else ""]
    if c.get("store_id"):
        parts.append(f"store {c['store_id']}")
    else:
        parts.append("no store on the claim")
    if c.get("sku_id"):
        parts.append(f"SKU {c['sku_id']}")
    if c.get("period_start") and c.get("period_end"):
        parts.append(f"period {c['period_start']} to {c['period_end']}")
    if c.get("claimed_units"):
        parts.append(f"claimed {c['claimed_units']} units")
    if c.get("raw_invoice_ref"):
        parts.append(f"invoice {c['raw_invoice_ref']}")
    return ", ".join(p for p in parts if p)


# ---------- BM25 ----------

class BM25:
    """Okapi BM25, k1=1.5, b=0.75 (the usual defaults): no dependency, same house style as the Wilson
    interval and the negative-binomial fit elsewhere in this repo."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.doc_len = [len(d) for d in docs]
        self.avgdl = (sum(self.doc_len) / self.n) if self.n else 0.0
        self.tf = [Counter(d) for d in docs]
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {t: math.log(1 + (self.n - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def scores(self, query_terms: list[str]) -> list[float]:
        out = [0.0] * self.n
        for term in query_terms:
            idf = self.idf.get(term)
            if idf is None:
                continue
            for i in range(self.n):
                f = self.tf[i].get(term, 0)
                if f == 0:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / (self.avgdl or 1))
                out[i] += idf * f * (self.k1 + 1) / denom
        return out

    def matched_terms(self, query_terms: list[str], doc_index: int) -> list[str]:
        return sorted({t for t in query_terms if self.tf[doc_index].get(t, 0) > 0}, key=lambda t: -self.idf.get(t, 0))


def _cosine(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    return num / (da * db) if da and db else 0.0


def _minmax(xs: list[float]) -> list[float]:
    lo, hi = min(xs, default=0.0), max(xs, default=0.0)
    return [0.0 for _ in xs] if hi <= lo else [(x - lo) / (hi - lo) for x in xs]


def char_ngrams(s: str, n: int = 3) -> set[str]:
    """Character n-grams of the alphanumeric content only, so "NP-1048151" and "np1048151" share grams
    with "NP1048151" the same way they would after a typo, a transposed digit, or a dropped prefix."""
    s = re.sub(r"[^a-z0-9]", "", s.lower())
    if len(s) < n:
        return {s} if s else set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def ngram_similarity(a: str, b: str, n: int = 3) -> float:
    """Jaccard similarity of two strings' character n-grams: no dependency, degrades gracefully for a
    one- or two-character edit (docs/decisions.md 125) the way an exact string match cannot."""
    A, B = char_ngrams(a, n), char_ngrams(b, n)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


@dataclass
class Hit:
    card: Card
    score: float
    bm25: float
    cosine: float | None
    fuzzy: float | None
    matched_terms: list[str]


class Retriever:
    """A search index over one partner's corpus. Build once, reuse for every claim's query."""

    def __init__(self, cards: list[Card], use_embeddings: bool = True, alpha: float = 0.5,
                mode: str | None = None, fuzzy_ref: bool = False, beta: float = 0.5):
        self.cards = cards
        self.alpha, self.beta = alpha, beta
        self.fuzzy_ref = fuzzy_ref
        self.bm25 = BM25([_tokenize(c.text) for c in cards])
        self.vectors: list[list[float]] | None = None
        if use_embeddings and cards:
            self.vectors = embeddings.embed_many([c.text for c in cards], mode=mode)

    def search(self, query: str, top_k: int = 5, kinds: set[str] | None = None, query_ref: str | None = None) -> list[Hit]:
        """kinds: restrict the candidates to these card kinds, e.g. {"promotion"}. Mirrors what a real
        investigator already knows without searching for it: a scan-back is never decided by an invoice,
        the way cpgos/agent/tools.py never looks a scan-back up in the invoice table either. Without it,
        every "claim" card (built from the same fields the query is) outscores everything else on pure
        text overlap, including the current claim's own card — found while designing the metric in
        docs/decisions.md (123).

        query_ref: the claim's own reference text, matched against each card's "ref" (only invoice
        cards have one) by character n-gram similarity when this retriever was built with fuzzy_ref=True
        — a typo or a transposed digit shares most of its trigrams with the true reference; an exact
        token match (BM25) shares none of them (docs/decisions.md 125)."""
        candidates = list(range(len(self.cards))) if kinds is None else [i for i, c in enumerate(self.cards) if c.kind in kinds]
        if not candidates:
            return []
        q_terms = _tokenize(query)
        bm25_all = self.bm25.scores(q_terms)
        bm25_raw = [bm25_all[i] for i in candidates]
        bm25_norm = _minmax(bm25_raw)
        if self.fuzzy_ref and query_ref:
            fuzzy_raw = [ngram_similarity(query_ref, self.cards[i].meta.get("ref", "")) for i in candidates]
            fuzzy_norm = _minmax(fuzzy_raw)
            cos_raw = [None] * len(candidates)
            hybrid = [self.beta * b + (1 - self.beta) * f for b, f in zip(bm25_norm, fuzzy_norm)]
        elif self.vectors is not None:
            q_vec = embeddings.embed_many([query])[0]
            cos_raw = [_cosine(q_vec, self.vectors[i]) for i in candidates]
            fuzzy_raw = [None] * len(candidates)
            cos_norm = _minmax(cos_raw)
            hybrid = [self.alpha * b + (1 - self.alpha) * c for b, c in zip(bm25_norm, cos_norm)]
        else:
            cos_raw = [None] * len(candidates)
            fuzzy_raw = [None] * len(candidates)
            hybrid = bm25_norm
        order = sorted(range(len(candidates)), key=lambda j: -hybrid[j])[:top_k]
        return [Hit(self.cards[candidates[j]], hybrid[j], bm25_raw[j], cos_raw[j], fuzzy_raw[j],
                    self.bm25.matched_terms(q_terms, candidates[j])) for j in order]
