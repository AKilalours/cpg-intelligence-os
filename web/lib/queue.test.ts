// Run: npm test. The list button once said "Show 12 more of 53" beside a tab that said 65 (issue #50).
import { test } from "node:test";
import assert from "node:assert/strict";
import { showingLabel } from "./queue.ts";

test("the list label names the whole list, not only what is hidden", () => {
  assert.equal(showingLabel(12, 65), "Showing 12 of 65 · show 12 more");
  assert.equal(showingLabel(60, 65), "Showing 60 of 65 · show 5 more");
});
