"""The recorder (scripts/public_snapshot.py) and the web reader (web/lib/snapshot.ts) must derive the same key
from the same request path; these cases are mirrored in web/lib/snapshot.test.ts."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("public_snapshot", Path(__file__).resolve().parents[1] / "scripts" / "public_snapshot.py")
snap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap)


def test_keys_match_the_web_reader():
    assert snap.key("/api/forecast/series?item=FOODS_3_120&store=CA_3") == "_api_forecast_series_item_FOODS_3_120_store_CA_3"
    assert snap.key("/api/promo/evidence?dept=") == "_api_promo_evidence_dept_"
    assert snap.key("/api/lost/cell?store=TX_2&week=2016-02-29") == "_api_lost_cell_store_TX_2_week_2016_02_29"


def test_replay_grid_paths_match_javascript_number_formatting():
    # JavaScript writes 0 as "0" and 0.2 as "0.2"; the recorder must write the same text or the key differs.
    assert [f"{x:g}" for x in snap.FAULTS] == ["0", "0.05", "0.1", "0.2", "0.3"]
    assert [f"{x:g}" for x in snap.AUDITS] == ["0.02", "0.05", "0.1", "0.2", "0.33", "0.5"]


def test_values_are_encoded_like_encodeURIComponent():
    assert snap.q("FOODS_3") == "FOODS_3" and snap.q("2016-02-29") == "2016-02-29" and snap.q("a b/c") == "a%20b%2Fc"


def test_importing_the_recorder_does_not_switch_the_process_to_read_only():
    # Regression: the flag was set at import, so collecting this test file made every later write test get 403.
    import os
    assert os.environ.get("CPGOS_READ_ONLY") != "1"


def test_every_evaluation_kind_a_page_fetches_is_recorded():
    """Regression: the public snapshot script missed kind=entities (decision 129) and kind=expected_seeds
    (decision 130) the first time each was added -- the page's own fetch list and the recorder's are two
    separate places that must agree, and nothing enforced it. Every "?kind=..." any page under web/app
    fetches from /api/evaluation/latest must appear in scripts/public_snapshot.py's own recorded paths,
    or the public copy silently shows nothing for it."""
    import re
    root = Path(__file__).resolve().parents[1]
    script_text = (root / "scripts" / "public_snapshot.py").read_text()
    kinds_wanted = set()
    for tsx in (root / "web" / "app").rglob("*.tsx"):
        kinds_wanted |= set(re.findall(r"evaluation/latest\?kind=([a-z0-9_]+)", tsx.read_text()))
    assert kinds_wanted, "no page fetches /api/evaluation/latest -- this test's own regex is stale"
    missing = [k for k in kinds_wanted if f"kind={k}" not in script_text]
    assert not missing, f"public_snapshot.py never fetches kind={missing} even though a page does"


def test_no_vendor_name_in_any_recorded_snapshot_file():
    """The public copy must read 'hosted model', never a vendor name (CLAUDE.md: no Claude/Anthropic/
    OpenAI in anything public-facing). Scans every file the recorder actually wrote, not just the code
    that writes them -- a stale, already-committed snapshot would otherwise slip through."""
    root = Path(__file__).resolve().parents[1] / "public-snapshot" / "snap"
    if not root.is_dir():
        pytest.skip("no public-snapshot/snap yet; run make public-snapshot")
    banned = ("claude", "anthropic", "openai")
    offenders = []
    for p in root.rglob("*.json"):
        text = p.read_text(errors="ignore").lower()
        hit = next((b for b in banned if b in text), None)
        if hit:
            offenders.append(f"{p.relative_to(root)}: {hit!r}")
    assert not offenders, f"vendor name(s) found in the public snapshot:\n" + "\n".join(offenders[:20])


def test_list_sizes_are_within_the_api_caps():
    # Regression: LIST_LIMIT was 200 while /api/forecast/find allows at most 100, so the recorder stopped with a 422.
    from cpgos.api import app as api
    route = next(r for r in api.app.routes if getattr(r, "path", "") == "/api/forecast/find")
    cap = next(p.field_info.metadata for p in route.dependant.query_params if p.name == "limit")
    le = next(m.le for m in cap if hasattr(m, "le"))
    assert snap.LIST_LIMIT <= le and snap.PROMO_LIST <= le


def _toy(answer: dict):
    """A tiny API whose answer the test can change between runs, plus a list that drives a detail page."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.get("/api/thing")(lambda: answer)
    app.get("/api/items")(lambda: answer["items"])
    app.get("/api/items/{i}")(lambda i: {"id": i})
    return TestClient(app)


def _run(out, client, check=False):
    rec = snap.Recorder(out=out, client=client, check=check)
    rec.get("/api/thing")
    for i in rec.get("/api/items"):
        rec.get(f"/api/items/{i}")
    return rec, rec.finish()


def test_a_changed_answer_is_re_recorded_not_reused(tmp_path):
    """Regression (decision 133): the recorder returned any file that already existed without asking the API,
    so a changed endpoint kept its old answer in the public copy. Fails on that behaviour."""
    answer = {"score": 0.86, "items": [1, 2]}
    c = _toy(answer)
    _run(tmp_path, c)
    f = tmp_path / "snap" / f"{snap.key('/api/thing')}.json"
    before = f.read_bytes()
    answer["score"] = 1.26
    rec, status = _run(tmp_path, c)
    assert f.read_bytes() != before and b"1.26" in f.read_bytes()
    assert rec.changed == [str(f.relative_to(tmp_path))] and status == 0


def test_a_stale_list_no_longer_decides_which_details_are_recorded(tmp_path):
    """A new item in a list gets its detail page; a dropped item's page is pruned as an orphan."""
    answer = {"score": 1, "items": [1, 2]}
    c = _toy(answer)
    _run(tmp_path, c)
    answer["items"] = [2, 3]
    _run(tmp_path, c)
    names = {p.name for p in (tmp_path / "snap").glob("*.json")}
    assert f"{snap.key('/api/items/3')}.json" in names
    assert f"{snap.key('/api/items/1')}.json" not in names


def test_check_mode_fails_loudly_and_writes_nothing(tmp_path):
    answer = {"score": 1, "items": [1]}
    c = _toy(answer)
    _run(tmp_path, c)
    assert _run(tmp_path, c, check=True)[1] == 0          # nothing changed: passes
    f = tmp_path / "snap" / f"{snap.key('/api/thing')}.json"
    before = f.read_bytes()
    answer["score"] = 2
    rec, status = _run(tmp_path, c, check=True)
    assert status == 1 and rec.changed and f.read_bytes() == before


def test_a_failed_request_prunes_nothing(tmp_path):
    """Regression (PR #48 review): a failed request was never marked as seen, so its file and, for a list,
    every detail page under it were pruned as orphans. A transient outage must delete nothing."""
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    down = {"items": False}
    app = FastAPI()

    @app.get("/api/items")
    def items():
        if down["items"]:
            raise HTTPException(500, "temporarily down")
        return [1, 2]

    app.get("/api/items/{i}")(lambda i: {"id": i})
    c = TestClient(app)

    def run():
        rec = snap.Recorder(out=tmp_path, client=c)
        for i in rec.get("/api/items", required=False) or []:
            rec.get(f"/api/items/{i}")
        return rec, rec.finish()

    run()
    before = sorted(p.name for p in (tmp_path / "snap").glob("*.json"))
    assert len(before) == 3
    down["items"] = True
    rec, status = run()
    assert rec.missing == ["/api/items"] and status == 0
    assert sorted(p.name for p in (tmp_path / "snap").glob("*.json")) == before   # nothing pruned
