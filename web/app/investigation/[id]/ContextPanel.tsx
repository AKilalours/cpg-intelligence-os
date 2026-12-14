import { asOfLine, freshness, totalRecords } from "@/lib/context";
import type { CaseContext } from "@/lib/types";

const TONE: Record<string, string> = { ok: "bg-forest", stale: "bg-tag", none: "bg-rule" };

export function ContextPanel({ c }: { c: CaseContext }) {
  return (
    <section aria-label="Context used" className="mb-6 rounded-2xl border border-rule bg-sheet p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl">Context used</h2>
        <p className="text-xs text-muted">{asOfLine(c)} · {totalRecords(c)} records</p>
      </div>
      <ul className="grid gap-2 sm:grid-cols-2">
        {c.sources.map((s) => {
          const f = freshness(s);
          return (
            <li key={s.key} className="rounded-xl bg-paper px-4 py-3">
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-sm font-semibold">{s.label}</span>
                <span className="text-sm tabular-nums">{s.count}</span>
              </div>
              <div className="mt-1 flex items-center gap-2 text-xs text-muted">
                <span aria-hidden className={`inline-block h-2 w-2 rounded-full ${TONE[f.tone]}`} />
                <span>{f.label}</span>
                {s.newest ? <span>· newest {s.newest}</span> : null}
              </div>
              <p className="mt-1 text-[11px] text-muted">{s.key === "terms" ? "agreement terms carry no date on file" : `known from ${s.rule}`}</p>
            </li>
          );
        })}
      </ul>
      <p className="mt-3 text-xs text-muted">
        only records that had arrived by this time; the simulated records carry event dates, so arrival follows
        the stated rule for each source
      </p>
    </section>
  );
}
