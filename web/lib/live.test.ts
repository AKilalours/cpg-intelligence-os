// Run: npm test. Pure helpers of the live upload-to-match page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { boxStyle, errorText, liveBase, parseSaved, reasons, remember } from "./live.ts";

test("the live server address: env wins, the public copy without one shows nothing, local defaults", () => {
  assert.equal(liveBase("https://x.onrender.com/", true), "https://x.onrender.com");
  assert.equal(liveBase(undefined, true), null);
  assert.equal(liveBase("", false), "http://localhost:8200");
  assert.equal(liveBase("http://evil.example", true), null);  // plain http only for this machine
});

test("boxes become percentages, bad boxes are dropped", () => {
  assert.deepEqual(boxStyle([0.1, 0.2, 0.3, 0.25]), { left: "10.00%", top: "20.00%", width: "20.00%", height: "5.00%" });
  assert.equal(boxStyle(null), null);
  assert.equal(boxStyle([0.3, 0.2, 0.1, 0.25]), null);
  assert.equal(boxStyle([0.1, 0.2, 0.3]), null);
});

test("engine reasons in a fixed order", () => {
  assert.deepEqual(reasons({ amount: "equals open balance", reference: "exact", other: 1 }),
                   ["Reference: exact", "Amount: equals open balance"]);
});

test("saved results: newest first, no duplicates, capped, junk ignored", () => {
  let l = parseSaved("not json");
  assert.deepEqual(l, []);
  for (let i = 1; i <= 8; i++) l = remember(l, { id: i, token: "t", label: `#${i}`, at: "" });
  l = remember(l, { id: 5, token: "t", label: "#5", at: "" });
  assert.deepEqual(l.map((s) => s.id), [5, 8, 7, 6, 4, 3]);
  assert.deepEqual(parseSaved(JSON.stringify([{ id: "1", token: "t", label: "x" }, ...l])).length, 6);
});

test("errors read the server's message first", () => {
  assert.equal(errorText(429, { message: "Too many requests." }), "Too many requests.");
  assert.equal(errorText(500, null), "The server answered 500.");
});
