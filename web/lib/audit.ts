import type { AuditExport } from "./types";

const ACTION: Record<string, string> = {
  recommendation: "agent recommended", letter_draft: "letter drafted and checked", deduction_assessed: "engine assessed",
  case_approve: "person approved", case_dispute: "person disputed", case_accept: "person accepted",
  case_request_sent: "person sent the request", deduction_dispute: "deduction disputed", deduction_accept: "deduction accepted",
};

export function actionLabel(a: string): string {
  return ACTION[a] ?? a.replace(/_/g, " ");
}

export function producedBy(e: AuditExport): string {
  const p = e.produced_by;
  if (p.run_key !== undefined) return `run ${p.run_key}, step ${(p.step ?? 0) + 1}, ${p.agent_version}`;
  return `${p.agent_version ?? "unknown agent"}; recorded before durable runs, so no run record exists`;
}

// "14 reads over 6 tools": the agent's inputs at a glance.
export function inputsLine(e: AuditExport): string {
  const tools = new Set(e.inputs.map((i) => i.tool));
  return `${e.inputs.length} read${e.inputs.length === 1 ? "" : "s"} over ${tools.size} tool${tools.size === 1 ? "" : "s"}`;
}

export function shortTime(iso: string): string {
  return iso.replace("T", " ").slice(0, 19);
}

export function exportFileName(e: AuditExport): string {
  return `audit-case-${e.case.case_id}-${e.case.claim_number}.json`;
}
