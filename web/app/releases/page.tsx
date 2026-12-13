import { NextSteps } from "@/components/Journey";
import { Notice, PageHeader, Section } from "@/components/ui";
import { api } from "@/lib/api";
import { pct } from "@/lib/format";

export const dynamic = "force-dynamic";

interface Release { release: number; label: string; date: string; value: number; k?: number; n?: number; ci95?: number[] | null;
  judge_groundedness?: number | null; judge_n?: number | null }
interface Track { kind: string; title: string; metric: string; higher_is_better: boolean; releases: Release[] }
interface Rates { n: number; ours_flagged: number; ours_rate: number | null; ours_ci95: number[] | null; judge_scored: number;
  judge_missing: number; judge_flagged: number; judge_rate: number | null; judge_ci95: number[] | null;
  mean_groundedness: number | null; planted_outcome?: { verbatim: number; reworded: number; not_judged: number }; judge_any_sentence_rate?: number | null;
  judge_any_sentence_n?: number }
interface JudgeKind { original: Rates; numeric_plant: Rates; nonnumeric_plant: Rates;
  agreement: { both_pass: number; only_ours_flags: number; only_judge_flags: number; both_flag: number };
  relevance: { scored: number; mean: number | null; below_0_5: number };
  disagreements: { text: string; ours_unsupported: string[]; groundedness: number }[] }
interface Releases { tracks: Track[]; judge: null | { version: string; flag_below: number; checker?: string; kinds: Record<string, JudgeKind> } }

export default async function ReleasesPage() {
  const r = await api<Releases>("/api/releases");
  return (
    <>
      <PageHeader title="Releases" purpose="Every model and prompt version, scored the same way, release after release." />
      {!r.ok ? <Notice kind="error" title="Releases unavailable">{r.error}</Notice> : (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            {r.data.tracks.map((t) => <TrackCard key={t.kind} t={t} />)}
          </div>
          {r.data.judge ? <JudgeSection j={r.data.judge} /> : null}
        </>
      )}
      <NextSteps steps={[
        { href: "/evaluation", title: "How each figure is scored", roles: ["leadership"] },
        { href: "/investigation", title: "Read a letter the checker passed", roles: ["deductions"] },
        { href: "/planning", title: "Forecast methods, side by side", roles: ["planning"] },
      ]} />
    </>
  );
}

function TrackCard({ t }: { t: Track }) {
  const W = 320, H = 110, P = 14;
  const vals = t.releases.flatMap((x) => [x.value, ...(x.ci95 ?? [])]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = hi - lo || 0.05;
  const y = (v: number) => H - P - ((v - (lo - span * 0.1)) / (span * 1.2)) * (H - 2 * P);
  const x = (i: number) => (t.releases.length === 1 ? W / 2 : P + (i * (W - 2 * P)) / (t.releases.length - 1));
  const last = t.releases[t.releases.length - 1];
  const best = t.releases.reduce((a, b) => ((t.higher_is_better ? b.value > a.value : b.value < a.value) ? b : a));
  return (
    <div className="rounded-2xl border border-rule bg-sheet p-5">
      <div className="flex items-baseline justify-between gap-3">
        <div className="font-bold">{t.title}</div>
        <div className="font-serif text-3xl font-light tabular-nums">{pct(last.value)}</div>
      </div>
      <div className="text-xs text-muted">{t.metric}</div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-3 h-28 w-full" role="img"
           aria-label={`${t.title}: ${t.releases.length} releases, latest ${pct(last.value)}`}>
        <polyline fill="none" stroke="#C9D8C6" strokeWidth="2" points={t.releases.map((r, i) => `${x(i)},${y(r.value)}`).join(" ")} />
        {t.releases.map((r, i) => (
          <g key={r.release}>
            {r.ci95 ? <line x1={x(i)} x2={x(i)} y1={y(r.ci95[0])} y2={y(r.ci95[1])} stroke="#9AAE96" strokeWidth="2" /> : null}
            <circle cx={x(i)} cy={y(r.value)} r={r === last ? 6 : 4} fill={r === last ? "#28543E" : "#fff"} stroke="#28543E" strokeWidth="2">
              <title>{`${r.label} (${r.date}): ${pct(r.value)}${r.n ? `, n = ${r.n}` : ""}${r.judge_groundedness != null ? `; judge groundedness ${r.judge_groundedness.toFixed(2)}` : ""}`}</title>
            </circle>
          </g>
        ))}
      </svg>
      <ol className="mt-2 flex flex-wrap gap-1.5 text-xs">
        {t.releases.map((r) => (
          <li key={r.release} className={`rounded-full px-2 py-0.5 ${r === last ? "bg-forest text-paper" : "bg-paper"}`}
              title={`${r.date}${r.n ? `, n = ${r.n}` : ""}`}>
            {r.label} · {pct(r.value)}{r === best && r !== last ? " ★" : ""}
          </li>
        ))}
      </ol>
    </div>
  );
}

const GROUPS: [keyof Pick<JudgeKind, "numeric_plant" | "nonnumeric_plant" | "original">, string][] = [
  ["numeric_plant", "Invented number planted"],
  ["nonnumeric_plant", "Invented claim planted, no number"],
  ["original", "Real text, nothing planted"],
];

function Bar({ label, rate, n, tone }: { label: string; rate: number | null; n: number; tone: string }) {
  return (
    <div className="grid grid-cols-[7rem_minmax(0,1fr)_4.5rem] items-center gap-2 text-sm">
      <span className="text-muted">{label}</span>
      <span className="h-2.5 rounded-full bg-paper"><span className={`block h-full rounded-full ${tone}`} style={{ width: `${(rate ?? 0) * 100}%` }} /></span>
      <span className="text-right tabular-nums">{rate == null ? "–" : pct(rate)}<span className="text-xs text-muted"> /{n}</span></span>
    </div>
  );
}

function JudgeSection({ j }: { j: NonNullable<Releases["judge"]> }) {
  const name: Record<string, string> = { letter: "Letters", explanation: "Agent explanations" };
  return (
    <Section title="Our number check against an outside judge"
             note={`Same real texts, errors planted on purpose. The judge flags groundedness below ${j.flag_below}; a judge that returns no score is counted as missing, never as a pass or a flag.`}>
      {j.checker ? <p className="mb-3 text-sm text-muted">{j.checker}</p> : null}
      <div className="grid gap-4 md:grid-cols-2">
        {Object.entries(j.kinds).map(([kind, k]) => (
          <div key={kind} className="rounded-2xl border border-rule bg-sheet p-5">
            <div className="mb-3 font-bold">{name[kind] ?? kind} <span className="text-sm font-normal text-muted">{k.original.n} texts</span></div>
            <div className="space-y-4">
              {GROUPS.map(([g, title]) => (
                <div key={g}>
                  <div className="mb-1 text-sm">{title} <span className="text-xs text-muted">(share flagged)</span></div>
                  <Bar label="Number check" rate={k[g].ours_rate} n={k[g].n} tone="bg-forest" />
                  <Bar label="Outside judge" rate={k[g].judge_rate} n={k[g].judge_scored} tone="bg-[#8A5A9E]" />
                  <Bar label="…any sentence" rate={k[g].judge_any_sentence_rate ?? null} n={k[g].judge_any_sentence_n ?? 0} tone="bg-[#C9B3D3]" />
                  {k[g].judge_missing ? <div className="text-xs text-muted">{k[g].judge_missing} not scored by the judge</div> : null}
                  {g === "nonnumeric_plant" && k[g].planted_outcome ? (
                    <div className="text-xs text-muted">The planted sentence: judged as written {k[g].planted_outcome.verbatim},
                      reworded by the judge first {k[g].planted_outcome.reworded}, skipped as trivial {k[g].planted_outcome.not_judged}</div>
                  ) : null}
                </div>
              ))}
            </div>
            <div className="mt-4 grid grid-cols-2 gap-1 text-center text-xs">
              <Cell n={k.agreement.both_pass} label="both pass" strong />
              <Cell n={k.agreement.only_judge_flags} label="only the judge flags" />
              <Cell n={k.agreement.only_ours_flags} label="only the number check flags" />
              <Cell n={k.agreement.both_flag} label="both flag" strong />
            </div>
            {k.disagreements.length ? (
              <details className="mt-3 text-sm">
                <summary className="cursor-pointer text-muted">Where they disagree on real text</summary>
                <ul className="mt-2 space-y-2">
                  {k.disagreements.map((d, i) => (
                    <li key={i} className="rounded-xl bg-paper p-3">
                      <div className="line-clamp-4">{d.text}</div>
                      <div className="mt-1 text-xs text-muted">judge {d.groundedness.toFixed(2)}; number check {d.ours_unsupported.length ? `found ${d.ours_unsupported.join(", ")}` : "passed"}</div>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
        ))}
      </div>
    </Section>
  );
}

function Cell({ n, label, strong }: { n: number; label: string; strong?: boolean }) {
  return (
    <div className={`rounded-xl p-2 ${strong ? "bg-paper" : "bg-[#F3EDE4]"}`}>
      <div className="font-serif text-2xl font-light">{n}</div>
      <div className="text-muted">{label}</div>
    </div>
  );
}
