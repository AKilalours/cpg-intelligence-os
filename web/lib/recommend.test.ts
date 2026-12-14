// Run: npm test. The promotion recommender in the browser (docs/decisions.md 144): same rule as the scored one.
import { test } from "node:test";
import assert from "node:assert/strict";
import { betaQuantile, breakEvenLift, chance, deptOf, rank, type Cut } from "./recommend.ts";

const close = (a: number, b: number, tol = 1e-4) => assert.ok(Math.abs(a - b) < tol, `${a} vs ${b}`);

test("the Beta range matches scipy's beta.ppf", () => {
  const ref: [number, number, number, number][] = [[9, 3, 0.584843, 0.895226], [2, 10, 0.049452, 0.310243],
    [112, 296, 0.246455, 0.30304], [1, 1, 0.1, 0.9], [4, 10, 0.141611, 0.444263]];
  for (const [a, b, lo, hi] of ref) { close(betaQuantile(0.1, a, b), lo); close(betaQuantile(0.9, a, b), hi); }
});

// The same hand-made history as tests/test_promo_recommend.py, so both implementations give the same numbers.
const H: Cut[] = [
  ...Array.from({ length: 10 }, (_, k) => ({ item: `A_1_${k}`, depth: 0.10, lift: k < 8 ? 0.8 : 0.0 })),
  ...Array.from({ length: 10 }, (_, k) => ({ item: `A_1_${10 + k}`, depth: 0.20, lift: k === 0 ? 2.5 : 0.3 })),
];

test("same answers as the Python recommender on the same cuts", () => {
  close(breakEvenLift(0.1, 0.3), 0.5);
  assert.equal(breakEvenLift(0.3, 0.3), Infinity);
  assert.equal(deptOf("FOODS_1_001"), "FOODS_1");
  close(chance(H, { dept: "A_1", depth: 0.10 }, 0.3).p, 9 / 12);
  close(chance(H, { dept: "A_1", depth: 0.20 }, 0.3).p, 2 / 12);
  const own = chance(H, { dept: "A_1", depth: 0.20, item: "A_1_10" }, 0.3);
  assert.equal(own.sameItem, 1); assert.equal(own.similar, 9); close(own.p, 4 / 14);
  assert.deepEqual(chance(H, { dept: "A_1", depth: 0.30 }, 0.3), { p: 0, lo: 0, hi: 0, similar: 0, sameItem: 0, need: Infinity });
  assert.equal(chance(H, { dept: "B_1", depth: 0.10 }, 0.3).p, 0.5);
});

test("planned cuts rank by chance, ties to the shallower cut", () => {
  const mk = (depth: number, p: number) => ({ plan: { dept: "A_1", depth }, chance: { p, lo: 0, hi: 0, similar: 0, sameItem: 0, need: 0 } });
  assert.deepEqual(rank([mk(0.2, 0.3), mk(0.1, 0.3), mk(0.15, 0.5)]).map((r) => r.plan.depth), [0.15, 0.1, 0.2]);
});
