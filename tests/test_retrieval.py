"""Evidence retrieval (docs/decisions.md 123): BM25 math, the corpus a supplier could search, kind
scoping, and the retrieval-informed investigator against the exact-join one on the same claims.

No test here calls Ollama: every retriever is built with use_embeddings=False, so these run without
a model and without network, like the rest of the suite.
"""

from __future__ import annotations

from cpgos.agent import investigate as inv
from cpgos.agent.evidence_gold import gold_records
from cpgos.agent.retrieval import BM25, Retriever, char_ngrams, claim_query, ngram_similarity, _minmax, build_corpus
from cpgos.agent.score import score
from cpgos.agent.tools import Tools
from cpgos.finance import deductions, evidence
from cpgos.finance.world import build_world
from cpgos.ingest.reference import load_deduction_codes
from tests.test_finance_world import cfg, sales_fixture


def _world(conn, damage: dict | None = None, **kw):
    load_deduction_codes(conn)
    sales = sales_fixture(weeks=kw.get("weeks", 40))
    build_world(conn, sales, cfg(**kw))
    ver = conn.execute("SELECT max(dataset_version_id) FROM dataset_version").fetchone()[0]
    sku = dict(conn.execute("SELECT sku_code, sku_id FROM product").fetchall())
    store = dict(conn.execute("SELECT external_code, store_id FROM store").fetchall())
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO sales_observation (obs_date, granularity, sku_id, store_id, units, shelf_price,
                                                          dataset_version_id) VALUES (%s, 'week', %s, %s, %s, %s, %s)""",
                        [(s.week, sku[s.item], store[s.store], s.units, s.price, ver) for s in sales])
    if damage is not None:
        evidence.degrade(conn, evidence.EvidenceConfig(**{k: 0.0 for k in evidence.EvidenceConfig.__dataclass_fields__
                                                          if k.startswith("p_")} | damage))
    deductions.save(conn, deductions.assess_all(conn))


def _retriever(conn, partner_id=None) -> Retriever:
    if partner_id is None:
        partner_id = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    return Retriever(build_corpus(conn, partner_id), use_embeddings=False)


# ---------- BM25 and fusion math ----------

def test_bm25_ranks_the_document_with_the_matching_term_first():
    docs = [["store", "nine", "ran", "no", "promotion"], ["store", "one", "ran", "a", "promotion"], ["unrelated", "words"]]
    bm = BM25(docs)
    scores = bm.scores(["one", "promotion"])
    assert scores[1] > scores[0] > scores[2]


def test_minmax_is_zero_width_safe():
    assert _minmax([]) == []
    assert _minmax([3.0, 3.0, 3.0]) == [0.0, 0.0, 0.0]
    assert _minmax([1.0, 2.0, 3.0]) == [0.0, 0.5, 1.0]


def test_matched_terms_are_ordered_by_how_rare_they_are():
    bm = BM25([["store", "one", "scanback"], ["store", "two", "scanback"], ["store", "nine", "promotion"]])
    # "one" appears in 1 of 3 docs (rarer, higher idf) than "store" (3 of 3): it should sort first.
    assert bm.matched_terms(["one", "store"], 0) == ["one", "store"]


# ---------- the corpus and kind scoping ----------

def test_corpus_has_a_card_per_promotion_pos_pair_claim_and_invoice(conn):
    _world(conn, damage={})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    cards = build_corpus(conn, partner)
    kinds = {c.kind for c in cards}
    assert kinds == {"promotion", "pos", "claim", "invoice", "term"}
    n_promos, n_invoices, n_claims = (conn.execute(q).fetchone()[0] for q in
                                      ("SELECT count(*) FROM promotion", "SELECT count(*) FROM invoice",
                                       "SELECT count(*) FROM deduction"))
    assert sum(c.kind == "promotion" for c in cards) == n_promos
    assert sum(c.kind == "invoice" for c in cards) == n_invoices
    assert sum(c.kind == "claim" for c in cards) == n_claims


def test_kind_scoping_keeps_a_claims_own_card_from_crowding_out_the_real_evidence(conn):
    """A claim's own query is built from the same fields its own 'claim' card is built from, so an
    unscoped search lets that card (and near-duplicates) outscore the promotion that actually decides
    it. docs/decisions.md 124 found this from the hit-rate numbers; this pins the fix."""
    _world(conn, damage={}, p_promo_overclaim=0.5)
    r = _retriever(conn)
    t = Tools(conn)
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        did = conn.execute("SELECT deduction_id FROM observed.deduction d JOIN deduction_code c USING (deduction_code_id) "
                           "WHERE c.code = 'WP' AND d.store_id IS NOT NULL LIMIT 1").fetchone()[0]
        c = t.claim(did)
    unscoped = r.search(claim_query(c), top_k=5)
    scoped = r.search(claim_query(c), top_k=5, kinds={"promotion"})
    assert all(h.card.kind == "promotion" for h in scoped)
    assert any(h.card.kind == "claim" for h in unscoped), "the claim's own card should dominate the unscoped search"


def test_search_with_an_empty_candidate_set_returns_nothing(conn):
    _world(conn, damage={})
    r = _retriever(conn)
    assert r.search("anything", kinds={"no_such_kind"}) == []


# ---------- gold, derived without touching the world generator ----------

def test_gold_matches_the_true_promotion_or_invoice_behind_each_claim(conn):
    _world(conn, damage={"p_promo_missing": 1.0}, p_promo_overclaim=0.3)
    ids = [r[0] for r in conn.execute("SELECT deduction_id FROM deduction")]
    gold = gold_records(conn, ids)
    truth = dict(conn.execute("SELECT deduction_id, reason FROM eval.gt_deduction"))
    for did, reason in truth.items():
        g = gold[did]
        if reason == "no_agreement":
            assert g["category"] == "no_record" and g["keys"] == set()
        elif g["category"] == "promotion":
            # The gold promotion really is on file at the claim's true store, SKU, and period.
            store, sku, p0, p1 = conn.execute(
                "SELECT store_id, sku_id, period_start, period_end FROM deduction WHERE deduction_id = %s", (did,)).fetchone()
            for kind, pid in g["keys"]:
                assert kind == "promotion"
                row = conn.execute("""SELECT 1 FROM promotion p JOIN promotion_sku ps USING (promotion_id)
                                      WHERE p.promotion_id = %s AND p.store_id = %s AND ps.sku_id = %s
                                        AND p.start_date <= %s AND p.end_date >= %s""",
                                   (pid, store, sku, p1, p0)).fetchone()
                assert row is not None


def test_gold_excludes_spoils_as_out_of_scope(conn):
    _world(conn, damage={})
    ids = [r[0] for r in conn.execute(
        """SELECT d.deduction_id FROM deduction d JOIN deduction_code c USING (deduction_code_id) WHERE c.code = 'WG'""")]
    assert ids, "scenario did not occur"
    gold = gold_records(conn, ids)
    assert all(gold[d]["category"] == "out_of_scope" and gold[d]["keys"] == set() for d in ids)


# ---------- the retrieval-informed investigator against today's, on the same claims ----------

def test_retrieval_informed_store_inference_agrees_with_the_exact_join(conn):
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    r = _retriever(conn)
    today = inv.investigate(conn)
    retrieved = inv.investigate(conn, retriever=r)
    by_id = {f.deduction_id: f for f in retrieved}
    missing_field_cases = [f for f in today if f.engine_rule == "scan_back_missing_fields"]
    assert missing_field_cases, "scenario did not occur"
    for f in missing_field_cases:
        assert by_id[f.deduction_id].action == f.action
        assert by_id[f.deduction_id].recoverable == f.recoverable


def test_retrieval_informed_price_drop_check_agrees_with_the_exact_join(conn):
    _world(conn, damage={"p_promo_missing": 1.0}, p_promo_overclaim=0.0)
    r = _retriever(conn)
    today = inv.investigate(conn)
    retrieved = inv.investigate(conn, retriever=r)
    by_id = {f.deduction_id: f for f in retrieved}
    no_agreement_cases = [f for f in today if f.engine_rule == "scan_back_no_agreement"]
    assert no_agreement_cases, "scenario did not occur"
    for f in no_agreement_cases:
        assert by_id[f.deduction_id].action == f.action


def test_default_retriever_none_reproduces_todays_agent_exactly(conn):
    _world(conn, damage={"p_promo_missing": 0.5, "p_claim_store_missing": 0.3}, p_promo_overclaim=0.5)
    ids = [r[0] for r in conn.execute("SELECT deduction_id FROM deduction")]
    a = inv.investigate(conn, ids)
    b = inv.investigate(conn, ids, retriever=None)
    assert [(f.action, str(f.recoverable)) for f in a] == [(f.action, str(f.recoverable)) for f in b]


def test_scoring_a_retrieval_informed_agent_runs_through_the_same_scorer(conn):
    _world(conn, damage={"p_promo_missing": 1.0, "p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    r = _retriever(conn)
    s = score(conn, inv.investigate(conn, retriever=r))
    assert s["all"]["claims"] > 0 and isinstance(s["all"]["false_disputes"]["k"], int)
    assert isinstance(s["all"]["true_recoverable_total"], str)  # Decimal already rendered to a JSON-safe string


# ---------- character n-gram fuzzy matching (docs/decisions.md 125) ----------

def test_ngram_similarity_degrades_gracefully_for_a_single_digit_edit():
    exact = ngram_similarity("NP1048151", "NP1048151")
    typo = ngram_similarity("NP1048121", "NP1048151")           # one digit different
    unrelated = ngram_similarity("NP1048121", "ZZ9999999")
    assert exact == 1.0
    assert 0 < typo < exact
    assert typo > unrelated


def test_char_ngrams_ignore_case_and_punctuation():
    assert char_ngrams("NP-1048109") == char_ngrams("np1048109")


def test_ngram_similarity_is_zero_for_an_empty_string():
    assert ngram_similarity("", "NP1048109") == 0.0
    assert ngram_similarity("NP1048109", "") == 0.0


def test_fuzzy_ref_falls_back_to_plain_bm25_without_a_query_ref(conn):
    """A promotion search never has a reference to fuzz against; fuzzy_ref must not change its ranking."""
    _world(conn, damage={}, p_promo_overclaim=0.5)
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    cards = build_corpus(conn, partner)
    plain = Retriever(cards, use_embeddings=False)
    fuzzy = Retriever(cards, use_embeddings=False, fuzzy_ref=True, beta=0.5)
    q = "WP, WALMART PROMO SCANBACK, store 1, SKU 2"
    assert [h.card.key for h in plain.search(q, top_k=5, kinds={"promotion"})] == \
        [h.card.key for h in fuzzy.search(q, top_k=5, kinds={"promotion"}, query_ref=None)]


def test_fuzzy_ref_finds_more_typos_than_plain_bm25(conn):
    """Not every typo is recovered (decisions.md 125 measured 58-64%, not 100%): this checks the
    aggregate claim, that fuzzy strictly improves on plain BM25, rather than picking one claim that
    happens to be among the ones it resolves."""
    _world(conn, damage={"p_ref_typo": 1.0})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        ids = [r[0] for r in conn.execute(
            """SELECT deduction_id FROM observed.deduction d JOIN deduction_code c USING (deduction_code_id)
               WHERE c.code = 'IA'""")]
        t = Tools(conn)
        claims = [t.claim(did) for did in ids]
    true_refs = dict(conn.execute("SELECT deduction_id, raw_invoice_ref FROM deduction WHERE deduction_id = ANY(%s)", (ids,)))
    assert any(c["raw_invoice_ref"] != true_refs[c["deduction_id"]] for c in claims), "scenario did not occur"
    cards = build_corpus(conn, partner)
    plain = Retriever(cards, use_embeddings=False)
    fuzzy = Retriever(cards, use_embeddings=False, fuzzy_ref=True, beta=0.5)
    plain_found = sum(true_refs[c["deduction_id"]] in {h.card.meta["ref"] for h in plain.search(claim_query(c), top_k=5, kinds={"invoice"})}
                      for c in claims)
    fuzzy_found = sum(true_refs[c["deduction_id"]] in
                      {h.card.meta["ref"] for h in fuzzy.search(claim_query(c), top_k=5, kinds={"invoice"}, query_ref=c["raw_invoice_ref"])}
                      for c in claims)
    assert fuzzy_found > plain_found


# ---------- resolving an invoice by search (docs/decisions.md 125) ----------

def test_a_damaged_reference_is_resolved_by_search_above_the_confidence_bar(conn):
    _world(conn, damage={"p_ref_typo": 1.0})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    r = Retriever(build_corpus(conn, partner), use_embeddings=False, fuzzy_ref=True, beta=0.5)
    today = inv.investigate(conn)
    retrieved = inv.investigate(conn, retriever=r)
    not_found = [f for f in today if f.engine_rule in ("shortage_invoice_not_found", "late_fee_invoice_not_found")]
    assert not_found, "scenario did not occur"
    resolved = [f for f in retrieved if f.deduction_id in {f2.deduction_id for f2 in not_found} and f.action != "request"]
    assert resolved, "fuzzy matching should resolve at least one damaged reference in this fixture"
    for f in resolved:
        assert any("found by search" in x["fact"] for x in f.facts)


def test_a_low_confidence_match_still_requests_the_invoice(conn):
    """Two near-identical candidates (same store, same SKU, same week, same amount) must not clear the
    margin bar: resolving on an ambiguous match would misstate the claim's own evidence, not just rank
    it low (docs/decisions.md 125, RESOLVE_MIN_MARGIN)."""
    from cpgos.agent.retrieval import Card
    did = 999999
    c = {"deduction_id": did, "partner_id": 1, "sku_id": 1, "store_id": 1, "code": "IA", "raw_reason": "SHORTAGE",
        "raw_invoice_ref": "NP0000001", "amount": "10.00", "claimed_units": "1", "period_start": None, "period_end": None}
    twins = [Card("invoice", ("invoice", 1), "Invoice NP0000011: store 1.", {"invoice_id": 1, "ref": "NP0000011"}),
            Card("invoice", ("invoice", 2), "Invoice NP0000021: store 1.", {"invoice_id": 2, "ref": "NP0000021"})]
    r = Retriever(twins, use_embeddings=False, fuzzy_ref=True, beta=0.5)
    f = inv.Finding(did, "R-9999999", "needs_evidence", "shortage_invoice_not_found", "accept", "")
    out = inv._resolve_invoice(None, c, f, r, "shortage_invoice_not_found")
    assert out is None


# ---------- candidate_stores is shared, not duplicated (docs/decisions.md 125) ----------

def test_candidate_stores_without_a_retriever_matches_infer_store(conn):
    """_infer_store calls candidate_stores for its candidates; this pins that the refactor still agrees
    with itself: however many candidates it finds is exactly what decides request vs. accept/dispute."""
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        ids = [r[0] for r in conn.execute("""SELECT d.deduction_id FROM observed.deduction d JOIN deduction_code c
                                             USING (deduction_code_id) WHERE c.code = 'WP' AND d.store_id IS NULL""")]
        assert ids, "scenario did not occur"
        t = Tools(conn)
        candidates = {did: inv.candidate_stores(t, t.claim(did), retriever=None) for did in ids}
    findings = {f.deduction_id: f for f in inv.investigate(conn, ids)}
    for did, (stores, promos, how, refinement) in candidates.items():
        f = findings[did]
        if len(stores) != 1:
            assert f.action == "request" and f.request == "the store this claim is for"
        else:
            assert f.action != "request" or f.request != "the store this claim is for"
            assert any(x["fact"] == "store inferred" and f"store {stores[0]}" in x["value"] for x in f.facts)
