"""Live per-store features vs the training read "as of" a day (docs/decisions.md 151), without a broker.

Events go straight to the consumer's apply step in the order the weeks become known, in small batches, exactly as
the stream consumer would hand them over. The measured run with Redpanda is scripts/live_features_run.py.
"""
import random
from datetime import date, timedelta

import pytest

from cpgos.stream import features as F

FIRST_MONDAY = date(2016, 1, 4)
WEEKS = 10


@pytest.fixture
def small_world(conn):
    """2 stores x 3 items x 10 weeks of POS, with zero-unit weeks, a missing item-week and a whole missing week."""
    partner = conn.execute("INSERT INTO trading_partner (name, partner_type) VALUES ('Retailer 01', 'retailer') "
                           "RETURNING partner_id").fetchone()[0]
    stores = [conn.execute("INSERT INTO store (partner_id, external_code) VALUES (%s, %s) RETURNING store_id",
                           (partner, f"S{i}")).fetchone()[0] for i in (1, 2)]
    skus = [conn.execute("INSERT INTO product (sku_code) VALUES (%s) RETURNING sku_id", (f"SKU-{i}",)).fetchone()[0]
            for i in (1, 2, 3)]
    dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                         VALUES ('live-test', 'pos.csv', 'x', 'test', 'real_anchored_generated')
                         RETURNING dataset_version_id""").fetchone()[0]
    rng = random.Random(151)
    rows = []
    for w in range(WEEKS):
        week = FIRST_MONDAY + timedelta(weeks=w)
        for s in stores:
            if s == stores[1] and w == 4:
                continue                                   # store 2 sent nothing for week 5
            for k in skus:
                if (s, k, w) == (stores[0], skus[2], 2):
                    continue                               # one missing item-week
                rows.append({"store_id": s, "sku_id": k, "week_start": week,
                             "units": 0 if rng.random() < 0.15 else rng.randint(1, 400), "dataset_version_id": dv})
    rows.sort(key=lambda r: (F.known_on(r["week_start"]), r["store_id"], r["sku_id"]))
    return conn, stores, rows


def events_for(rows, start_offset=0, topic="pos-live"):
    out = []
    for n, r in enumerate(rows):
        _, value = F.encode(r)
        out.append(F.decode(topic, r["store_id"] % 2, start_offset + n, 1_700_000_000_000 + n, value))
    return out


def stream(conn, events, batch=7):
    return sum(F.apply(conn, events[i:i + batch]) for i in range(0, len(events), batch))


def all_days():
    return [FIRST_MONDAY + timedelta(days=d) for d in range(0, WEEKS * 7 + 20)]


def test_live_and_training_give_identical_values_for_the_same_moment(small_world):
    conn, stores, rows = small_world
    assert stream(conn, events_for(rows)) == len(rows)
    r = F.compare_live_and_training(conn)
    # per store: one history row per known day except the last, plus the live row
    assert r["compared"] == WEEKS + (WEEKS - 1) and r["mismatch_count"] == 0, r["mismatches"]
    # a history row stays right for every day it is valid for, not only its first day
    for store_id, day, *vals in conn.execute(f"SELECT store_id, valid_day, {', '.join(F.FIELDS)} "
                                              "FROM store_feature_history"):
        for later in range(7):                                  # the next week is known 7 or more days later
            assert F.training_features(conn, store_id, day + timedelta(days=later)) == dict(zip(F.FIELDS, vals))


def test_live_serving_now_equals_training_as_of_its_day(small_world):
    conn, stores, rows = small_world
    stream(conn, events_for(rows))
    for s in stores:
        live = F.live_features(conn, s)
        assert {k: live[k] for k in F.FIELDS} == F.training_features(conn, s, live["valid_day"])
    last = FIRST_MONDAY + timedelta(weeks=WEEKS - 1)
    assert F.live_features(conn, stores[0])["last_week"] == last


def test_the_training_read_never_sees_a_week_known_after_its_day(small_world):
    conn, stores, rows = small_world
    stream(conn, events_for(rows))
    pairs = [(s, d) for s in stores for d in all_days()]
    r = F.future_leak_check(conn, pairs)
    assert r["pairs"] == len(pairs) and r["moved"] == 0, r["examples"]
    first = FIRST_MONDAY + timedelta(days=8)                    # nothing is known before the first week + 9 days
    assert F.training_features(conn, stores[0], first) is None
    assert F.training_features(conn, stores[0], first + timedelta(days=1))["last_week"] == FIRST_MONDAY


def test_the_leak_check_catches_a_training_read_that_peeks_ahead(small_world, monkeypatch):
    conn, stores, rows = small_world
    stream(conn, events_for(rows))
    monkeypatch.setattr(F, "TRAINING_SQL", F.TRAINING_SQL.replace("week_start + 9 <= %(day)s", "week_start <= %(day)s"))
    assert F.future_leak_check(conn, [(stores[0], FIRST_MONDAY + timedelta(days=30))])["moved"] == 1


def test_the_comparison_catches_a_wrong_live_value(small_world):
    conn, stores, rows = small_world
    stream(conn, events_for(rows))
    conn.execute("UPDATE store_feature_history SET units_4wk = units_4wk + 1 WHERE store_id = %s "
                 "AND valid_day = (SELECT min(valid_day) FROM store_feature_history)", (stores[0],))
    assert F.compare_live_and_training(conn)["mismatch_count"] == 1


def test_pos_table_matches_the_source_row_for_row(small_world):
    conn, _, rows = small_world
    stream(conn, events_for(rows))
    got = conn.execute("SELECT store_id, sku_id, week_start, units FROM retailer_pos_week ORDER BY 1, 2, 3").fetchall()
    assert got == sorted((r["store_id"], r["sku_id"], r["week_start"], r["units"]) for r in rows)


def test_replaying_the_whole_topic_changes_nothing(small_world):
    conn, _, rows = small_world
    events = events_for(rows)
    stream(conn, events)
    before = F.state_fingerprint(conn)
    assert stream(conn, events, batch=11) == 0                  # same offsets: every receipt already exists
    assert F.state_fingerprint(conn) == before


def test_a_resent_week_with_new_offsets_adds_nothing_to_the_features(small_world):
    conn, _, rows = small_world
    stream(conn, events_for(rows))
    before = F.state_fingerprint(conn)
    resent = events_for(rows[-12:], start_offset=10_000)        # a producer retry: same data, new offsets
    assert stream(conn, resent) == 12
    after = F.state_fingerprint(conn)
    assert after["receipts"] == before["receipts"] + 12
    assert {k: after[k] for k in ("pos_hash", "features_hash", "history_rows")} == \
           {k: before[k] for k in ("pos_hash", "features_hash", "history_rows")}


def test_a_late_week_is_counted_not_hidden(small_world):
    conn, stores, rows = small_world
    late = [r for r in rows if r["store_id"] == stores[0] and r["week_start"] == FIRST_MONDAY + timedelta(weeks=3)]
    on_time = [r for r in rows if r not in late]
    stream(conn, events_for(on_time))
    stream(conn, events_for(late, start_offset=5_000))
    assert conn.execute("SELECT late_events FROM store_feature_live WHERE store_id = %s",
                        (stores[0],)).fetchone()[0] == len(late)
    live = F.live_features(conn, stores[0])                     # the live row still ends up right
    assert {k: live[k] for k in F.FIELDS} == F.training_features(conn, stores[0], live["valid_day"])
