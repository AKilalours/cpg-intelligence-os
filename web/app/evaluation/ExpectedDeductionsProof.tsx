type Rate = { k: number; n: number; rate: number | null; ci95: [number, number] | null };
export type ExpectedDeductionsReport = {
  report_id: number;
  body: {
    version: string; ledgers: number; margin: string;
    pooled: { claims_in_scope: number; overclaim_claims: number; valid_claims: number;
             flag_precision: Rate; flag_recall: Rate; valid_claims_wrongly_flagged: Rate;
             engine_false_dispute_rate: Rate; engine_missed_overclaims: Rate; base_rate_of_inflated_claims?: Rate;
             dollars_caught_before_payment: string; dollars_still_missed: string; dollars_at_stake_engine_missed: string };
    pooled_pos_descriptive?: { precision: Rate; recall: Rate; valid_claims_wrongly_flagged: Rate };
  };
};

function pct(r: Rate): string {
  return r.rate === null ? "n/a" : `${Math.round(r.rate * 1000) / 10}%`;
}

// A forecast-based pre-flag for inflated scan-back claims -- tried, scored once, and honestly not
// shipped (docs/decisions.md 130). Checked for a bug before being accepted as a loss: the identical
// flag logic against the engine's own real-POS number (descriptive only, not part of the ship rule)
// scores far better, which rules out a shared plumbing problem.
export function ExpectedDeductionsProof({ r }: { r: ExpectedDeductionsReport }) {
  const p = r.body.pooled;
  const pos = r.body.pooled_pos_descriptive;
  return (
    <section aria-label="Expected deductions from the plan" className="mb-14 rounded-3xl border border-rule bg-sheet p-6 md:p-10">
      <div className="mb-6 flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-3xl">Expected deductions from the plan -- evaluated, not shipped</h2>
        <span className="text-sm text-muted">{r.body.version} · {r.body.ledgers} held-out simulated ledgers · report {r.report_id}</span>
      </div>
      <p className="mb-6 text-sm text-muted">
        For each scan-back claim with a real promotion on file, a forecast (no training, $0) estimates
        what the claim should be from the promotion's terms, before any POS data or the claim itself
        exists; a claim far above that estimate is flagged. Scored once against today's engine on{" "}
        {p.claims_in_scope.toLocaleString()} claims ({p.overclaim_claims} genuinely inflated,{" "}
        {p.valid_claims} genuinely valid).
      </p>
      <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
        <div><div className="text-sm text-muted">Valid claims wrongly flagged</div>
          <div className="font-serif text-4xl font-light tabular-nums text-tag">{pct(p.valid_claims_wrongly_flagged)}</div>
          <div className="text-xs text-muted">vs the engine's own {pct(p.engine_false_dispute_rate)} false-dispute rate -- same measure, same 693 valid claims</div></div>
        <div><div className="text-sm text-muted">Flag precision</div>
          <div className="font-serif text-4xl font-light tabular-nums">{pct(p.flag_precision)}</div>
          <div className="text-xs text-muted">
            {p.base_rate_of_inflated_claims
              ? <>equals the base rate of inflated claims ({pct(p.base_rate_of_inflated_claims)}): no lift over guessing</>
              : <>of {p.flag_precision.n} flagged</>}
          </div></div>
        <div><div className="text-sm text-muted">Flag recall</div>
          <div className="font-serif text-4xl font-light tabular-nums">{pct(p.flag_recall)}</div>
          <div className="text-xs text-muted">of {p.flag_recall.n} real overclaims</div></div>
        <div><div className="text-sm text-muted">Dollars caught before payment</div>
          <div className="font-serif text-4xl font-light tabular-nums">${p.dollars_caught_before_payment}</div>
          <div className="text-xs text-muted">of ${p.dollars_at_stake_engine_missed} the engine alone would not have stopped</div></div>
      </div>
      <p className="mt-4 text-sm text-muted">
        Fails on either reading: wrongly flagging valid claims and the engine's false-dispute rate are the
        like-for-like comparison, both a share of the same valid claims; precision and the false-dispute
        rate are a different measure and are not divided against each other, but precision alone already
        shows no lift over the base rate.
      </p>
      {pos ? (
        <p className="mt-2 text-sm text-muted">
          Not a plumbing bug: the identical flag logic checked against the engine's own real-POS number
          instead (descriptive only, not part of the ship decision) scores precision {pct(pos.precision)},
          recall {pct(pos.recall)}, {pct(pos.valid_claims_wrongly_flagged)} of valid claims wrongly flagged
          -- the join and the margin arithmetic are sound. The forecast itself (a plain local baseline,
          not promotion-aware) is the problem: it does not know a promotion is about to lift demand.
        </p>
      ) : null}
      <p className="mt-2 text-sm text-muted">
        Not wired into any claim page or the Today page -- no "expected vs. claimed" bar, no "inflated
        before paid" card, since neither was earned.
      </p>
    </section>
  );
}
