// Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { dollars, worstCell } from "./grid.ts";

test("the worst week is found exactly, even when rounding makes many cells look alike (issue #50)", () => {
  const g = [[4900, 5326.4, 0], [5100, 5299.9, 1200]];          // all of the big ones round to "$5K"
  assert.deepEqual(worstCell(g), [0, 1]);
  assert.equal(dollars(g[0][1]), "$5,326");
  assert.equal(worstCell([[0, 0], [0, 0]]), null);
});
