"""Learning from reviewer corrections (decision 148): attributed, two agreeing people before memory decides,
disagreement goes to a person, and the frozen score reproduces exactly."""

import json
from pathlib import Path

import pytest

from cpgos.codes import baselines, data, learn

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def nb():
    return baselines.CharNaiveBayes([e for e in data.generate() if e.split == "train"])


def test_wording_drops_reference_noise():
    assert learn.wording("PO#4471 Catalina INV NP1234567") == learn.wording("catalina str 0042 wk12") == "catalina"


def test_every_correction_needs_a_known_category_and_a_reviewer():
    m = learn.CorrectionMemory()
    with pytest.raises(ValueError):
        m.add("CATALINA", "coupons", "ana")
    with pytest.raises(ValueError):
        m.add("CATALINA", "coupon", "  ")


def test_one_correction_is_not_enough_and_disagreement_goes_to_a_person(nb):
    r = learn.Router(nb, learn.CorrectionMemory())
    assert r.decide("CATALINA 7/14").route in ("person", "reader")
    r.memory.add("CATALINA INV NP991", "coupon", "ana")
    assert r.decide("catalina wk3").route != "memory"
    r.memory.add("Catalina STR 0012", "coupon", "ben")
    d = r.decide("CATALINA PO#5511")
    assert (d.route, d.category) == ("memory", "coupon")
    r.memory.add("catalina", "advertising", "cy")
    assert r.decide("CATALINA").route == "blocked"


def test_without_learning_the_memory_is_ignored(nb):
    m = learn.CorrectionMemory()
    for who in ("ana", "ben", "cy"):
        m.add("CATALINA", "coupon", who)
    assert learn.Router(nb, m, learn=False).decide("CATALINA").route != "memory"


def test_the_frozen_score_reproduces(nb, tmp_path, monkeypatch):
    import scripts.learn_corrections as lc
    monkeypatch.setattr(lc, "REPORT", tmp_path / "r.json")
    assert lc.cmd_score(force=True) == 0
    got = json.loads((tmp_path / "r.json").read_text())
    want = json.loads((ROOT / "reports" / f"{learn.RULE_VERSION}_test.json").read_text())
    assert got == want
    clean, noisy = got["runs"]["reviewer_error_0pct"], got["runs"]["reviewer_error_5pct"]
    assert clean["no_memory"]["sent_to_people"] == 249 and clean["with_memory"]["sent_to_people"] == 34
    assert clean["with_memory"]["accepted_wrong"] == 0 and noisy["with_memory"]["accepted_wrong"] == 0
    assert noisy["one_confirmation_not_shipped"]["accepted_wrong"] == 12
    for run in (clean, noisy):
        assert run["seen_phrasings_after_learning"]["right"] == 400
