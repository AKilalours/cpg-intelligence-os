import type { EvidencePanel as Panel } from "@/lib/types";

const KIND_LABEL: Record<string, string> = {
  promotion: "Promotion on file", pos: "POS and shelf price", claim: "Earlier claim",
  invoice: "Invoice", term: "Agreement term",
};

function bar(score: number, top: number): string {
  return `${top > 0 ? Math.max(4, Math.round((score / top) * 100)) : 0}%`;
}

function ReferenceCompare({ r }: { r: NonNullable<Panel["reference"]> }) {
  if (r.exact_match) return null;
  return (
    <div className="mb-3 rounded-xl bg-tag/20 px-4 py-3">
      <p className="text-xs font-semibold text-muted">the reference on this claim does not exactly match a record on file</p>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-sm">
        <span className="rounded bg-paper px-2 py-0.5 font-mono">{r.on_claim}</span>
        <span className="text-muted">closest on file</span>
        <span className="rounded bg-paper px-2 py-0.5 font-mono">{r.closest_on_file}</span>
        <span className="text-xs text-muted">confidence {Math.round(r.confidence * 100)}%</span>
      </div>
    </div>
  );
}

export function EvidencePanel({ p }: { p: Panel }) {
  if (!p.results.length) return null;
  const top = p.results[0]?.score ?? 0;
  return (
    <section aria-label="Evidence found" className="mb-6 rounded-2xl border border-rule bg-sheet p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl">Evidence found</h2>
        <p className="text-xs text-muted">
          searched {p.kinds ? p.kinds.map((k) => KIND_LABEL[k] ?? k).join(" + ") : "every record on file"}
        </p>
      </div>
      {p.reference ? <ReferenceCompare r={p.reference} /> : null}
      <ol className="space-y-2">
        {p.results.map((h, i) => (
          <li key={i} className="rounded-xl bg-paper px-4 py-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <span className="mr-2 rounded-full bg-sheet px-2 py-0.5 text-[11px] font-semibold text-muted">
                  {KIND_LABEL[h.kind] ?? h.kind}
                </span>
                <span className="text-sm">{h.text}</span>
              </div>
              <span className="shrink-0 text-xs tabular-nums text-muted">#{i + 1}</span>
            </div>
            <div className="mt-2 flex items-center gap-2">
              <div className="h-1.5 w-24 overflow-hidden rounded-full bg-sheet">
                <div className="h-full rounded-full bg-forest" style={{ width: bar(h.score, top) }} />
              </div>
              <span className="text-[11px] text-muted">
                matched: {h.matched_terms.slice(0, 5).join(", ") || "no shared words"}
              </span>
            </div>
          </li>
        ))}
      </ol>
      <p className="mt-3 text-xs text-muted">
        a search over the evidence on file, ranked by how well each record matches this claim, not a lookup by a
        key this claim might not have
      </p>
    </section>
  );
}
