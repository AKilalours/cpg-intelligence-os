// Run: npm test. The "Context used" panel (docs/decisions.md 142).
import { test } from "node:test";
import assert from "node:assert/strict";
import { asOfLine, freshness, totalRecords } from "./context.ts";
import type { CaseContext, ContextSource } from "./types.ts";

const src = (key: string, newest: string | null, days: number | null, note?: string): ContextSource =>
  ({ key, label: key, rule: "", count: newest ? 3 : 0, newest, freshness_days: days, rows: [], note });

test("freshness reads as days old, and a weekly feed over two weeks behind is stale", () => {
  assert.deepEqual(freshness(src("pos", "2016-03-01", 0)), { label: "current to the day", tone: "ok" });
  assert.deepEqual(freshness(src("pos", "2016-02-01", 15)), { label: "15 days old", tone: "stale" });
  assert.deepEqual(freshness(src("invoice", "2016-01-01", 60)), { label: "60 days old", tone: "ok" });
});

test("terms have no date, and an empty source says why", () => {
  assert.equal(freshness(src("terms", null, null)).label, "no date on file");
  assert.equal(freshness(src("pos", null, null, "the claim names no store and item")).label,
               "the claim names no store and item");
  assert.equal(freshness(src("delivery", null, null)).label, "nothing on file yet");
});

test("the as-of line says where the time sits against the claim's arrival", () => {
  const c = (as_of: string, received: boolean): CaseContext => ({ case_id: 1, claim_number: "R-1", version: "v",
    as_of, claim_arrived: "2016-03-02", claim_received: received, sources: [src("pos", "2016-03-01", 1)] });
  assert.equal(asOfLine(c("2016-03-02", true)), "as of 2016-03-02, the day the claim arrived");
  assert.match(asOfLine(c("2016-01-15", false)), /before the claim arrived/);
  assert.equal(totalRecords(c("2016-03-02", true)), 3);
});
