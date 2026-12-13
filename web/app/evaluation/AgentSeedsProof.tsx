type Rate = { k: number; n: number; rate: number; ci95: [number, number] | null };
type Side = { false_disputes: Rate; false_approvals: Rate; undecided_or_requests: number };
export type AgentSeeds = {
  report_id: number; agent: string; worlds: number;
  all_regions: { claims: number; agent: Side; engine: Side; paired: { false_disputes: { p_value: number } } };
};

// The population behind the headline "1 wrongful dispute against the engine's 24" (Today, Investigate),
// shown where it can be checked (tester report, issue #50).
export function AgentSeedsProof({ s }: { s: AgentSeeds }) {
  const a = s.all_regions;
  const row = (label: string, ag: Rate, en: Rate) => (
    <div>
      <div className="text-sm text-muted">{label}</div>
      <div className="mt-2 flex items-end gap-6">
        <div><div className="font-serif text-6xl font-light tabular-nums text-forest">{ag.k}</div><div className="text-sm">agent, of {ag.n.toLocaleString()}</div></div>
        <div className="pb-1"><div className="font-serif text-3xl font-light tabular-nums text-muted">{en.k}</div><div className="text-xs text-muted">engine alone, of {en.n.toLocaleString()}</div></div>
      </div>
    </div>
  );
  return (
    <section aria-label="Investigation agent across held-out ledgers" className="mb-6 rounded-3xl border border-forest bg-sheet p-6 md:p-10">
      <div className="mb-6 flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-3xl">The headline: {s.worlds} held-out simulated ledgers</h2>
        <span className="text-sm text-muted">{s.agent} · {a.claims.toLocaleString()} claims · report {s.report_id}</span>
      </div>
      <div className="grid gap-6 md:grid-cols-2">
        {row("Valid claims disputed", a.agent.false_disputes, a.engine.false_disputes)}
        {row("Invalid claims approved", a.agent.false_approvals, a.engine.false_approvals)}
      </div>
      <p className="mt-4 text-sm text-muted">Same claims for both, paired test p = {a.paired.false_disputes.p_value.toExponential(0)}. The block below is a different, smaller population: one ledger, scored once.</p>
    </section>
  );
}
