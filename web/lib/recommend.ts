// Which planned price cuts are likely to pay back (docs/decisions.md 144); the same rule as
// cpgos/forecast/recommend.py, run in the browser over the real cuts the page already has.
// Example at a 30% margin: a 10% cut needs +50% sales; of the similar earlier cuts in its department that
// reached +50%, plus the item's own earlier cuts counted three times, the chance is the mean of
// Beta(1 + reached, 1 + did not), with an 80% range from that Beta's 10th and 90th percentiles.

export const DEPT_WINDOW = 0.025;
export const ITEM_WINDOW = 0.05;
export const ITEM_WEIGHT = 3;
const EPS = 1e-9;

export function breakEvenLift(depth: number, margin: number): number {
  return depth < margin ? depth / (margin - depth) : Infinity;
}

// "FOODS_1_001" is in department "FOODS_1" (M5 item codes carry their department).
export function deptOf(item: string): string {
  return item.split("_").slice(0, 2).join("_");
}

export interface Cut { item: string; depth: number; lift: number }
export interface Planned { dept: string; depth: number; item?: string }
export interface Chance { p: number; lo: number; hi: number; similar: number; sameItem: number; need: number }

export function chance(cuts: Cut[], plan: Planned, margin: number): Chance {
  const need = breakEvenLift(plan.depth, margin);
  if (!isFinite(need)) return { p: 0, lo: 0, hi: 0, similar: 0, sameItem: 0, need };
  let yes = 0, no = 0, similar = 0, sameItem = 0;
  for (const c of cuts) {
    const mine = plan.item !== undefined && c.item === plan.item && Math.abs(c.depth - plan.depth) <= ITEM_WINDOW + EPS;
    const dept = !mine && deptOf(c.item) === plan.dept && Math.abs(c.depth - plan.depth) <= DEPT_WINDOW + EPS;
    if (!mine && !dept) continue;
    const w = mine ? ITEM_WEIGHT : 1;
    if (c.lift >= need - EPS) yes += w; else no += w;
    if (mine) sameItem += 1; else similar += 1;
  }
  const a = 1 + yes, b = 1 + no;
  return { p: a / (a + b), lo: betaQuantile(0.1, a, b), hi: betaQuantile(0.9, a, b), similar, sameItem, need };
}

export function rank<T extends { chance: Chance; plan: Planned }>(rows: T[]): T[] {
  return [...rows].sort((x, y) => y.chance.p - x.chance.p || x.plan.depth - y.plan.depth);   // ties: shallower first
}

// ---------- the Beta distribution's quantile, exactly (no library) ----------

function logGamma(x: number): number {          // Lanczos approximation
  const g = [76.18009172947146, -86.50532032941677, 24.01409824083091, -1.231739572450155,
             0.1208650973866179e-2, -0.5395239384953e-5];
  let y = x;
  const t = x + 5.5 - (x + 0.5) * Math.log(x + 5.5);
  let s = 1.000000000190015;
  for (const c of g) s += c / ++y;
  return -t + Math.log((2.5066282746310005 * s) / x);
}

function betaCF(x: number, a: number, b: number): number {   // continued fraction for the incomplete beta
  const TINY = 1e-300;
  let c = 1, d = 1 - ((a + b) * x) / (a + 1);
  d = 1 / (Math.abs(d) < TINY ? TINY : d);
  let h = d;
  for (let m = 1; m <= 300; m++) {
    const m2 = 2 * m;
    let aa = (m * (b - m) * x) / ((a + m2 - 1) * (a + m2));
    d = 1 + aa * d; d = 1 / (Math.abs(d) < TINY ? TINY : d);
    c = 1 + aa / c; c = Math.abs(c) < TINY ? TINY : c;
    h *= d * c;
    aa = (-(a + m) * (a + b + m) * x) / ((a + m2) * (a + m2 + 1));
    d = 1 + aa * d; d = 1 / (Math.abs(d) < TINY ? TINY : d);
    c = 1 + aa / c; c = Math.abs(c) < TINY ? TINY : c;
    const del = d * c;
    h *= del;
    if (Math.abs(del - 1) < 1e-12) break;
  }
  return h;
}

export function betaCdf(x: number, a: number, b: number): number {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  const front = Math.exp(logGamma(a + b) - logGamma(a) - logGamma(b) + a * Math.log(x) + b * Math.log(1 - x));
  return x < (a + 1) / (a + b + 2) ? (front * betaCF(x, a, b)) / a : 1 - (front * betaCF(1 - x, b, a)) / b;
}

export function betaQuantile(q: number, a: number, b: number): number {
  let lo = 0, hi = 1;
  for (let i = 0; i < 60; i++) {
    const mid = (lo + hi) / 2;
    if (betaCdf(mid, a, b) < q) lo = mid; else hi = mid;
  }
  return (lo + hi) / 2;
}
