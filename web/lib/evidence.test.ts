// Run: npm test. Case 903 (claim R-0001117), as the public copy recorded it (issue #50).
import { test } from "node:test";
import assert from "node:assert/strict";
import { isAssumedTerm, splitEvidence } from "./evidence.ts";

const R903 = [
  { score: 1.0, matched_terms: ["spoils"], text: "Agreement term spoils_allowance_pct: 0.0100 (source: assumption)." },
  { score: 0.458, matched_terms: ["to"], text: "Agreement term late_shipment_fee: 250.0000 (source: https://...)" },
  { score: 0, matched_terms: [], text: "Agreement term dispute_window_days: 180.0000 (source: https://...)" },
  { score: 0, matched_terms: [], text: "Agreement term payment_terms_days: 30.0000 (source: assumption)." },
];

test("only records sharing a meaningful word with the claim are shown as evidence", () => {
  const { shown, other } = splitEvidence(R903);
  assert.deepEqual(shown.map((r) => r.score), [1.0]);          // "to" alone is not a match
  assert.equal(other.length, 3);
});

test("an assumed agreement term is recognised so the page can say where it came from", () => {
  assert.equal(isAssumedTerm(R903[0].text), true);
  assert.equal(isAssumedTerm(R903[1].text), false);
});
