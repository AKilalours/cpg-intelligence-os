"use client";

import { useMemo, useState } from "react";
import { chance, rank, type Cut, type Planned } from "@/lib/recommend";
import type { PromoEvidence, PromoRecommenderReport } from "@/lib/types";

const GREEN = "#2F7D55", RED = "#B3402F";
const pct = (x: number) => `${Math.round(x * 100)}%`;

function Held({ r }: { r: PromoRecommenderReport }) {
  const s = r.share_paid_back_in_top;
  const rows: [string, number, string][] = [["This ranking", s.recommender, GREEN], ["Shallowest cut first", s.shallowest, "#8C9A2E"],
                                            ["Random choice", s.random, "#1F2A24"], ["Deepest cut first", s.deepest, RED]];
  return (
    <div className="rounded-2xl border border-rule bg-paper p-4">
      <p className="text-sm font-bold">Checked once on the last 8 weeks, held out</p>
      <p className="text-xs text-muted">share of the top {r.top_k} of {r.candidates} real cuts that paid back at a {pct(r.margin)} margin</p>
      <div className="mt-3 space-y-1.5 text-sm">
        {rows.map(([label, v, c]) => (
          <div key={label} className="grid grid-cols-[9.5rem_1fr_2.5rem] items-center gap-2">
            <span>{label}</span>
            <span className="h-2.5 rounded-full bg-sheet"><span className="block h-full rounded-full" style={{ width: `${v * 100}%`, background: c }} /></span>
            <span className="text-right tabular-nums">{pct(v)}</span>
          </div>
        ))}
      </div>
      <p className="mt-3 text-xs text-muted">
        It beat random choice by {Math.round(r.vs_random.difference * 100)} points (95% interval{" "}
        {Math.round(r.vs_random.ci95[0] * 100)} to {Math.round(r.vs_random.ci95[1] * 100)}). Ranking by the shallowest cut alone did
        nearly as well: the {Math.round(r.vs_shallowest_reported_only.difference * 100)}-point gap is within noise, so most of
        this ranking is the break-even arithmetic, not the history.
      </p>
    </div>
  );
}

export function PlannedCuts({ all, margin, depth, dept }: { all: PromoEvidence; margin: number; depth: number; dept: string }) {
  const cuts: Cut[] = useMemo(() => all.item.map((item, i) => ({ item, depth: all.depth[i], lift: all.lift[i] })), [all]);
  const depts = Object.keys(all.depts);
  const home = dept || depts.find((d) => d === "FOODS_3") || depts[0];
  const [plans, setPlans] = useState<Planned[]>([0.1, 0.15, 0.2, 0.3].map((d) => ({ dept: home, depth: d })));
  const rows = useMemo(() => rank(plans.map((plan, key) => ({ key, plan, chance: chance(cuts, plan, margin) }))),
                       [plans, cuts, margin]);
  const add = () => setPlans((p) => [...p, { dept: home, depth: Math.round(depth * 100) / 100 }]);
  const drop = (k: number) => setPlans((p) => p.filter((_, i) => i !== k));
  const edit = (k: number, change: Partial<Planned>) => setPlans((p) => p.map((x, i) => (i === k ? { ...x, ...change } : x)));
  return (
    <section aria-label="Planned cuts, ranked" className="rounded-2xl border border-rule bg-sheet p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl">Planned cuts, ranked</h2>
        <button type="button" onClick={add} className="rounded-full bg-ink px-4 py-1.5 text-sm font-bold text-paper">
          Add a {pct(depth)} cut
        </button>
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <ol className="space-y-2">
          {rows.map(({ key, plan, chance: c }, i) => (
            <li key={key} className="rounded-xl bg-paper px-4 py-3">
              <div className="flex flex-wrap items-center gap-3">
                <span className="w-6 text-xs tabular-nums text-muted">#{i + 1}</span>
                <select aria-label="Department" value={plan.dept} onChange={(e) => edit(key, { dept: e.target.value })}
                        className="rounded-lg border border-rule bg-sheet px-2 py-1 text-sm">
                  {depts.map((d) => <option key={d} value={d}>{d.replace("_", " ")}</option>)}
                </select>
                <label className="flex items-center gap-2 text-sm">
                  <input type="range" min={0.1} max={0.5} step={0.01} value={plan.depth} aria-label="Cut depth"
                         onChange={(e) => edit(key, { depth: Number(e.target.value) })} />
                  <span className="w-10 tabular-nums">{pct(plan.depth)}</span>
                </label>
                <span className="text-xs text-muted">{isFinite(c.need) ? `needs +${Math.round(c.need * 100)}% sales` : "deeper than the margin"}</span>
                <span className="ml-auto font-serif text-3xl font-light tabular-nums">{pct(c.p)}</span>
                <button type="button" aria-label="Remove this cut" onClick={() => drop(key)} className="text-xs text-muted hover:text-ink">remove</button>
              </div>
              <div className="mt-2 flex items-center gap-3">
                <div className="relative h-2 flex-1 rounded-full bg-sheet" aria-label={`80% range ${pct(c.lo)} to ${pct(c.hi)}`}>
                  <div className="absolute h-full rounded-full opacity-40" style={{ left: `${c.lo * 100}%`, width: `${Math.max(0.5, (c.hi - c.lo) * 100)}%`, background: GREEN }} />
                  <div className="absolute -top-0.5 h-3 w-0.5 bg-ink" style={{ left: `${c.p * 100}%` }} />
                </div>
                <span className="w-56 text-[11px] text-muted">
                  {isFinite(c.need) ? `80% range ${pct(c.lo)} to ${pct(c.hi)}, from ${c.similar.toLocaleString()} similar real cuts`
                                    : "every unit sells at or below cost"}
                </span>
              </div>
            </li>
          ))}
        </ol>
        {all.recommender ? <Held r={all.recommender} /> : null}
      </div>
      <p className="mt-3 text-xs text-muted">
        Chance a cut pays back at your {pct(margin)} margin: the share of real cuts in the same department within 2.5 points
        of this depth whose sales lift reached this cut&apos;s break-even, with a flat starting assumption, and the range that
        many cuts allows.
      </p>
    </section>
  );
}
