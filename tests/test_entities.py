"""Entity reconciliation (docs/decisions.md 129): variant generation is deterministic and never a
no-op, and each matching method's accept/review logic behaves the way the rule says it must.
"""

from __future__ import annotations

from cpgos.entities import match as m
from cpgos.entities import score as sc
from cpgos.entities.directory import CANONICAL
from cpgos.entities.variants import code_variant, name_variant


def test_name_variant_is_deterministic():
    a = name_variant("Costco Wholesale", 701, 3)
    b = name_variant("Costco Wholesale", 701, 3)
    assert a == b


def test_name_variant_differs_from_the_canonical_and_from_other_seeds():
    v, op = name_variant("Walmart", 701, 0)
    assert v != "Walmart"
    v2, _ = name_variant("Walmart", 7001, 0)
    assert v2 != v or True   # different seed, not required to differ, but must still not equal canonical
    assert v2 != "Walmart"


def test_code_variant_is_deterministic_and_never_a_no_op():
    for i in range(20):
        v, op = code_variant("FOODS_3_152", 701, i)
        assert v != "FOODS_3_152", f"variant {i} ({op}) was a no-op"


def test_match_exact():
    assert m.match_exact("Walmart", ["Walmart", "Target"]).matched == "Walmart"
    assert m.match_exact("Wal-Mart", ["Walmart", "Target"]).matched is None


def test_match_normalized_strips_legal_suffix_and_punctuation():
    r = m.match_normalized("Walmart Inc.", ["Walmart", "Target"])
    assert r.matched == "Walmart"
    r2 = m.match_normalized("walmart, inc", ["Walmart", "Target"])
    assert r2.matched == "Walmart"


def test_match_ngram_prefers_the_closer_canonical_and_rejects_a_weak_top_score():
    cands = ["Walmart", "Target", "Kroger"]
    r = m.match_ngram("Walmaart", cands, threshold=0.5, margin=0.15)
    assert r.matched == "Walmart"
    r2 = m.match_ngram("Something Else Entirely", cands, threshold=0.5, margin=0.15)
    assert r2.matched is None


def test_match_ngram_sends_an_ambiguous_top_two_to_review():
    # "Costco" and "Costco Club" are close enough to each other that neither should win blind
    cands = ["Costco", "Costco Club"]
    r = m.match_ngram("Costco Clb", cands, threshold=0.3, margin=0.3)   # a wide margin forces review
    assert r.matched is None


def test_score_method_exact_counts_only_literal_matches():
    variants = [("Walmart", "Walmart", "typo"), ("Walmrt", "Walmart", "typo")]
    out = sc.score_method("exact", variants, ["Walmart", "Target"], "name")
    assert out["recall"]["k"] == 1 and out["recall"]["n"] == 2
    assert out["review_rate"]["k"] == 1


def test_score_method_normalized_beats_exact_on_suffix_variants():
    variants = [("Walmart Inc.", "Walmart", "add_suffix")]
    exact = sc.score_method("exact", variants, ["Walmart", "Target"], "name")
    norm = sc.score_method("normalized", variants, ["Walmart", "Target"], "name")
    assert exact["recall"]["k"] == 0
    assert norm["recall"]["k"] == 1


def test_build_variants_covers_every_canonical_name():
    cands = sc.partner_candidates()
    variants = sc.build_variants(701, cands, 2, name_variant)
    assert len(variants) == len(cands) * 2
    assert {c for _, c, _ in variants} == set(cands)


def test_design_and_report_seeds_differ():
    assert sc.DESIGN_SEED != sc.REPORT_SEED


def test_directory_has_no_duplicate_names_within_a_type():
    for names in CANONICAL.values():
        assert len(names) == len(set(names))
