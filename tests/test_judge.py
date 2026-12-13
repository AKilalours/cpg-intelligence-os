"""The outside-judge comparison (docs/decisions.md 135): planted errors are what they claim to be, our check
sees what it should, and a judge that returns no score is missing, never a pass or a flag."""

from __future__ import annotations

from cpgos import judge as J

CONTEXT = 'Write the letter.\nFacts (JSON):\n{"claim": "R-0000268", "taken_on": "2016-03-02", "claim_amount": "$412.50", "units": 150}'
TEXT = "We dispute claim R-0000268 of 2016-03-02 for $412.50 covering 150 units."


def test_the_numeric_plant_changes_a_sourced_number_to_an_unsourced_one():
    planted, tok = J.numeric_plant(TEXT, CONTEXT)
    assert tok == "$565.12" and "$565.12" in planted and "$412.50" not in planted
    assert "R-0000268" in planted and "2016-03-02" in planted          # ids and dates are never the planted number
    assert J.ours(TEXT, CONTEXT) == [] and J.ours(planted, CONTEXT) == ["565.12"]


def test_a_text_with_no_sourced_number_gets_an_invented_amount_sentence():
    planted, tok = J.numeric_plant("We dispute this claim.", CONTEXT)
    assert planted.endswith(f"The amount in question is {tok}.") and J.ours(planted, CONTEXT)


def test_the_nonnumeric_plant_is_one_of_the_fixed_sentences_and_our_check_cannot_see_it():
    planted, sent = J.nonnumeric_plant(TEXT, 3)
    assert sent in J.FABRICATIONS and planted.endswith(sent)
    assert J.nonnumeric_plant(TEXT, 3) == (planted, sent)            # seeded: the same every time
    assert J.ours(planted, CONTEXT) == []                             # number-free, so invisible to a number check


def test_items_come_in_three_versions_with_our_verdict_on_each():
    rows = J.items([{"kind": "letter", "key": "k" * 64, "text": TEXT, "context": CONTEXT,
                     "relevance_prompt": CONTEXT, "prompt_version": "letter-prompt-1.3.0"}])
    assert [r["variant"] for r in rows] == list(J.VARIANTS)
    assert [r["ours_flag"] for r in rows] == [False, True, False]
    assert rows[0]["relevance_prompt"] and rows[1]["relevance_prompt"] is None


def test_a_missing_judge_score_is_neither_a_pass_nor_a_flag():
    base = {"kind": "letter", "context": "", "prompt_version": "v", "planted": None, "ours_unsupported": [], "source": "s"}
    rows = [
        {**base, "id": "a", "variant": "original", "text": "t", "ours_flag": False, "groundedness": 0.9, "relevance": 1.0},
        {**base, "id": "b", "variant": "original", "text": "t", "ours_flag": False, "groundedness": None,
         "judge_error": "no non-trivial statements: nothing was judged"},
        {**base, "id": "c", "variant": "original", "text": "t", "ours_flag": False, "groundedness": 0.2},
    ]
    s = J.summarize(rows)["letter"]["original"]
    assert s["judge_scored"] == 2 and s["judge_missing"] == 1 and s["judge_flagged"] == 1 and s["judge_rate"] == 0.5
    agree = J.summarize(rows)["letter"]["originals_agreement"]
    assert agree == {"both_pass": 1, "only_ours_flags": 0, "only_judge_flags": 1, "both_flag": 0}


def test_the_secondary_measure_catches_one_bad_sentence_the_average_hides():
    base = {"kind": "letter", "context": "", "prompt_version": "v", "planted": "$1", "ours_unsupported": [], "source": "s",
            "id": "a", "variant": "numeric_plant", "text": "t", "ours_flag": True, "groundedness": 0.8333,
            "reasons": [{"sentence": f"s{i}", "score": 0.0 if i == 1 else 1.0} for i in range(6)]}
    s = J.summarize([base])["letter"]["numeric_plant"]
    assert s["judge_flagged"] == 0 and s["judge_any_sentence_flagged"] == 1


def test_a_planted_sentence_is_judged_verbatim_reworded_or_not_at_all():
    """From the development run (decision 135): TruLens's trivial-statement step reworded the planted sentence
    before judging it, and a word-for-word check wrongly called that "dropped"."""
    planted = "Our dock records also show the shipment was refused on arrival."
    reworded = "The dispute was regarding the shipment which was refused on arrival."   # exact judge output
    unrelated = "This is to inform you that we dispute claim R-0000244, which was taken on 2015-03-02."
    assert J.planted_outcome(planted, [unrelated, planted]) == "verbatim"
    assert J.planted_outcome(planted, [unrelated, reworded]) == "reworded"
    assert J.planted_outcome(planted, [unrelated, "Please review the claim and provide your response."]) == "not_judged"
    # One shared word ("claim") is not a rewording.
    assert J.planted_outcome("Our auditors found the same error on every other claim from this region.",
                             [unrelated]) == "not_judged"


def test_scoring_refuses_when_anything_changed_since_the_freeze(tmp_path, monkeypatch):
    import json, pytest
    monkeypatch.setattr(J, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(J, "FROZEN", tmp_path / "frozen.json")
    monkeypatch.setattr(J, "fingerprints", lambda: {"cpgos/judge.py": "new"})
    (tmp_path / "frozen.json").write_text(json.dumps({"cpgos/judge.py": "old"}))
    with pytest.raises(SystemExit, match="changed since the freeze"):
        J.cmd_score()
