"""The forecast endpoints serve the published file as is: search, one series, and the summary."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cpgos.api import app as api


@pytest.fixture
def client(tmp_path, monkeypatch):
    n, H = 3, 8
    f = tmp_path / "published.npz"
    rm = np.array([[0.9, 0.8], [0.7, 0.9], [np.nan, np.nan]], dtype=np.float32)    # columns: ses, lgbm
    np.savez_compressed(
        f, version=np.array("forecast-test"), gbm=np.array("gbm-x"), item=np.array(["FOODS_1", "FOODS_2", "HOBBIES_9"]),
        store=np.array(["CA_1", "CA_1", "TX_2"]), dept=np.array(["F1", "F1", "H1"]), cls=np.array(["smooth", "lumpy", "no_sales"]),
        weeks=np.array([f"2015-{1 + k // 4:02d}-0{1 + k % 4}" for k in range(60)]), future_weeks=np.array([f"2016-06-0{k + 1}" for k in range(H)]),
        history=np.ones((n, 52), np.float32), actual=np.full((n, H), np.nan, np.float32), price=np.ones((n, 60), np.float32),
        methods=np.array(["ses", "lgbm"]), test_fc=np.ones((n, 2, H), np.float32), test_rmsse=rm,
        test_lo=np.zeros((n, H), np.float32), test_hi=np.full((n, H), 2, np.float32), future=np.ones((n, H), np.float32),
        future_lo=np.zeros((n, H), np.float32), future_hi=np.full((n, H), 3, np.float32),
        dollars=np.array([500, 900, 0], np.float32))
    monkeypatch.setattr(api, "_PUBLISHED", f)
    api._forecasts.cache_clear()
    return TestClient(api.app)


def test_find_sorts_by_dollars_and_by_where_lightgbm_won_or_lost(client):
    assert [r["item"] for r in client.get("/api/forecast/find").json()] == ["FOODS_2", "FOODS_1", "HOBBIES_9"]
    assert client.get("/api/forecast/find?sort=win").json()[0]["item"] == "FOODS_1"        # 0.9 -> 0.8
    assert client.get("/api/forecast/find?sort=loss").json()[0]["item"] == "FOODS_2"       # 0.7 -> 0.9
    assert [r["item"] for r in client.get("/api/forecast/find?q=hob&store=TX_2").json()] == ["HOBBIES_9"]


def test_series_returns_every_part_and_missing_values_as_null(client):
    r = client.get("/api/forecast/series?item=FOODS_2&store=CA_1").json()
    assert set(r["test"]) == {"ses", "lgbm"} and len(r["future"]) == 8 and r["actual"][0] is None
    assert client.get("/api/forecast/series?item=NOPE&store=CA_1").status_code == 404


def test_summary_without_reports_still_answers(client):
    r = client.get("/api/forecast/summary").json()
    assert r["series"] == 3 and r["classes"]["lumpy"] == 1 and r["stores"] == ["CA_1", "TX_2"]


def test_summary_serves_the_prophet_sample_without_its_series_list(client, tmp_path, monkeypatch):
    """Decision 132: the sample comparison reaches Planning; the 3,000 audited series ids stay in the report."""
    import json
    sc = {"wrmsse": 1.0, "series_scored": 2}
    (tmp_path / "prophet-1.0.0_test.json").write_text(json.dumps({
        "sample": 2, "sample_by_class": {"smooth": 2}, "verdict": "lgbm_wins", "test_weeks": ["a", "b"],
        "scores": {k: sc for k in ("lgbm", "prophet", "ses", "theta")},
        "paired": {"lgbm_vs_prophet": {"difference": -0.4, "ci95": [-0.6, -0.2], "relative": -0.3, "series": 2},
                   "lgbm_vs_ses": {}},
        "sample_series": ["FOODS_1|CA_1", "FOODS_2|CA_1"]}))
    monkeypatch.setattr(api, "_REPORTS", tmp_path)
    t = client.get("/api/forecast/summary").json()["sample_test"]
    assert t["verdict"] == "lgbm_wins" and set(t["paired"]) == {"lgbm_vs_prophet"}
    assert set(t["scores"]) == {"lgbm", "prophet", "ses"} and "sample_series" not in t


def test_win_and_loss_rank_by_money_not_by_tiny_items(tmp_path, monkeypatch):
    # Regression: ranking by raw error difference put $5-a-year items at the top of "lost most".
    n, H = 2, 8
    f = tmp_path / "p.npz"
    np.savez_compressed(
        f, version=np.array("v"), gbm=np.array("g"), item=np.array(["TINY", "BIG"]), store=np.array(["CA_1", "CA_1"]),
        dept=np.array(["F", "F"]), cls=np.array(["lumpy", "smooth"]), weeks=np.array(["2015-01-05"] * 60),
        future_weeks=np.array(["2016-06-06"] * H), history=np.ones((n, 52), np.float32), actual=np.ones((n, H), np.float32),
        price=np.ones((n, 60), np.float32), methods=np.array(["ses", "lgbm"]), test_fc=np.ones((n, 2, H), np.float32),
        test_rmsse=np.array([[1.0, 3.0], [0.8, 0.9]], np.float32), test_lo=np.zeros((n, H), np.float32),
        test_hi=np.ones((n, H), np.float32), future=np.ones((n, H), np.float32), future_lo=np.zeros((n, H), np.float32),
        future_hi=np.ones((n, H), np.float32), dollars=np.array([5, 90000], np.float32))
    monkeypatch.setattr(api, "_PUBLISHED", f)
    api._forecasts.cache_clear()
    assert TestClient(api.app).get("/api/forecast/find?sort=loss").json()[0]["item"] == "BIG"


def test_promo_evidence_by_department(tmp_path, monkeypatch):
    f = tmp_path / "e.npz"
    np.savez_compressed(f, dept=np.array(["FOODS_1", "FOODS_1", "HOBBIES_1"]), item=np.array(["A", "B", "C"]),
                        store=np.array(["CA_1"] * 3), week=np.array(["2015-01-05"] * 3),
                        depth=np.array([0.1, 0.2, 0.3], np.float32), lift=np.array([0.5, -0.2, 1.0], np.float32),
                        regular=np.ones(3, np.float32), units=np.ones(3, np.float32), baseline=np.ones(3, np.float32),
                        temporary=np.array([True, False, False]))
    monkeypatch.setattr(api, "_PROMO", f)
    api._promo.cache_clear()
    c = TestClient(api.app)
    r = c.get("/api/promo/evidence?dept=FOODS_1").json()
    assert r["count"] == 2 and r["depts"] == {"FOODS_1": 2, "HOBBIES_1": 1} and r["lift"] == [0.5, -0.2]
    assert c.get("/api/promo/evidence").json()["count"] == 3


def test_lost_sales_summary_cell_and_item(tmp_path, monkeypatch):
    f = tmp_path / "l.npz"
    np.savez_compressed(f, item=np.array(["A", "A", "B"]), store=np.array(["CA_1", "CA_1", "TX_1"]),
                        dept=np.array(["F1", "F1", "H1"]), week=np.array(["2016-01-04", "2016-01-11", "2016-01-04"]),
                        sold=np.zeros(3, np.float32), expected=np.array([10, 12, 4], np.float32),
                        price=np.array([2, 2, 5], np.float32), lost=np.array([20, 24, 20], np.float32),
                        surprise=np.array([5, 6, 4], np.float32), detector=np.array("neg_binomial"), threshold=np.array(3.0))
    monkeypatch.setattr(api, "_LOST", f)
    monkeypatch.setattr(api, "_REPORTS", tmp_path)
    api._lost.cache_clear()
    c = TestClient(api.app)
    s = c.get("/api/lost/summary").json()
    assert s["lost"] == 64 and s["stores"] == ["CA_1", "TX_1"] and s["grid"] == [[20, 24], [20, 0]]
    assert s["top"][0] == {"item": "A", "store": "CA_1", "lost": 44, "weeks": 2} and s["test"] is None
    assert [r["item"] for r in c.get("/api/lost/cell?store=CA_1&week=2016-01-04").json()] == ["A"]
    assert [r["week"] for r in c.get("/api/lost/item?item=A&store=CA_1").json()] == ["2016-01-04", "2016-01-11"]
