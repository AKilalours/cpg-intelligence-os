// Run: npm test. The Audit trail tab (docs/decisions.md 143).
import { test } from "node:test";
import assert from "node:assert/strict";
import { actionLabel, exportFileName, inputsLine, producedBy, shortTime } from "./audit.ts";
import type { AuditExport } from "./types.ts";

const base = (produced_by: AuditExport["produced_by"]): AuditExport => ({
  version: "audit-export-1.0.0",
  case: { case_id: 903, claim_number: "R-0001117", status: "awaiting_approval", opened_at: "2026-12-01T10:00:00",
          deduction_id: 1117, amount: "511.47", deduction_status: "open" },
  produced_by,
  inputs: [{ tool: "claim", params: ["1117"], rows: 1 }, { tool: "trade_term", params: ["1", "spoils"], rows: 1 },
           { tool: "claim", params: ["1116"], rows: 1 }],
  recommendation: null, calculations: [], checks: { engine: [], letters: [] }, human_decisions: [], timeline: [],
});

test("a case says which run and step produced it, or that it predates runs", () => {
  assert.equal(producedBy(base({ agent_version: "investigator-1.1.0", run_key: "agent-score", step: 0 })),
               "run agent-score, step 1, investigator-1.1.0");
  assert.match(producedBy(base({ agent_version: "investigator-1.1.0", note: "before" })), /before durable runs/);
});

test("inputs, labels, times and the file name read plainly", () => {
  const e = base({ agent_version: "v" });
  assert.equal(inputsLine(e), "3 reads over 2 tools");
  assert.equal(actionLabel("case_dispute"), "person disputed");
  assert.equal(actionLabel("something_new"), "something new");
  assert.equal(shortTime("2026-12-14T11:27:14.123456-05:00"), "2026-12-14 11:27:14");
  assert.equal(exportFileName(e), "audit-case-903-R-0001117.json");
});
