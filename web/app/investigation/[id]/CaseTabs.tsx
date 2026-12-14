"use client";

import { useEffect, useState, type ReactNode } from "react";
import { actionLabel, exportFileName, inputsLine, producedBy, shortTime } from "@/lib/audit";
import type { AuditExport } from "@/lib/types";

function download(e: AuditExport) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(e, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = exportFileName(e);
  a.click();
  URL.revokeObjectURL(url);
}

function AuditTrail({ e }: { e: AuditExport }) {
  return (
    <section aria-label="Audit trail" className="mb-6 rounded-2xl border border-rule bg-sheet p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl">Audit trail</h2>
        <button type="button" onClick={() => download(e)}
                className="rounded-full border border-rule bg-paper px-3 py-1 text-xs font-semibold hover:border-ink">
          Download the export (JSON)
        </button>
      </div>
      <p className="mb-3 text-sm">{producedBy(e)}</p>
      {e.produced_by.idempotency_key ? (
        <p className="mb-3 break-all font-mono text-[11px] text-muted">key {e.produced_by.idempotency_key}</p>
      ) : null}
      <ol className="mb-4 space-y-1 border-l border-rule pl-4">
        {e.timeline.map((t, i) => (
          <li key={i} className="text-sm">
            <span className="mr-2 tabular-nums text-xs text-muted">{shortTime(t.at)}</span>
            {actionLabel(t.action)}
            {t.actor === "human" && t.who ? <span className="text-muted"> by {t.who}</span> : null}
          </li>
        ))}
      </ol>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-xl bg-paper px-4 py-3">
          <p className="text-sm font-semibold">Inputs</p>
          <p className="text-xs text-muted">{inputsLine(e)}</p>
          <ul className="mt-1 space-y-0.5 text-[11px] text-muted">
            {e.inputs.slice(0, 12).map((i, k) => (
              <li key={k} className="font-mono">{i.tool}({i.params.join(", ")}) {"->"} {i.rows} row{i.rows === 1 ? "" : "s"}</li>
            ))}
          </ul>
        </div>
        <div className="rounded-xl bg-paper px-4 py-3">
          <p className="text-sm font-semibold">Checks</p>
          <ul className="mt-1 space-y-1 text-xs">
            {e.checks.engine.map((a, k) => (
              <li key={`e${k}`}>engine {a.engine_version}: {a.verdict.replace(/_/g, " ")} ({a.rule.replace(/_/g, " ")})</li>
            ))}
            {e.checks.letters.map((l, k) => (
              <li key={`l${k}`}>
                letter, prompt {l.prompt_version ?? "unknown"}:{" "}
                {l.passed ? "every number found in the case facts" : `refused, numbers not in the facts: ${(l.numbers_not_in_the_facts ?? []).join(", ")}`}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted">
            {e.calculations.length} calculation{e.calculations.length === 1 ? "" : "s"} recorded;{" "}
            {e.human_decisions.length ? `${e.human_decisions.length} decision${e.human_decisions.length === 1 ? "" : "s"} by a person`
                                      : "no decision by a person yet"}
          </p>
        </div>
      </div>
    </section>
  );
}

export function CaseTabs({ audit, children }: { audit: AuditExport | null; children: ReactNode }) {
  const [tab, setTab] = useState<"case" | "audit">("case");
  // A link ending in #audit opens the audit trail directly (for an auditor sent one case).
  useEffect(() => {
    if (audit && window.location.hash === "#audit") setTab("audit");
  }, [audit]);
  const tabs: [typeof tab, string][] = [["case", "Case"], ["audit", "Audit trail"]];
  return (
    <>
      <div role="tablist" className="mb-4 flex gap-2">
        {tabs.map(([k, label]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} disabled={k === "audit" && !audit}
                  onClick={() => { setTab(k); history.replaceState(null, "", k === "audit" ? "#audit" : " "); }}
                  className={`rounded-full px-4 py-1.5 text-sm font-semibold ${tab === k ? "bg-ink text-paper" : "bg-sheet text-muted hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </div>
      {tab === "audit" && audit ? <AuditTrail e={audit} /> : children}
    </>
  );
}
