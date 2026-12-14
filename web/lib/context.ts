import type { CaseContext, ContextSource } from "./types";

// A weekly feed more than two weeks behind the as-of day is stale for a claim about that period.
export const STALE_DAYS = 14;

export type Fresh = { label: string; tone: "ok" | "stale" | "none" };

export function freshness(s: ContextSource): Fresh {
  if (s.key === "terms") return { label: "no date on file", tone: "none" };
  if (s.newest === null || s.freshness_days === null) return { label: s.note ?? "nothing on file yet", tone: "none" };
  const d = s.freshness_days;
  const label = d === 0 ? "current to the day" : `${d} day${d === 1 ? "" : "s"} old`;
  return { label, tone: (s.key === "pos" || s.key === "prices") && d > STALE_DAYS ? "stale" : "ok" };
}

export function asOfLine(c: CaseContext): string {
  if (c.as_of === c.claim_arrived) return `as of ${c.as_of}, the day the claim arrived`;
  return c.claim_received ? `as of ${c.as_of}, after the claim arrived on ${c.claim_arrived}`
                          : `as of ${c.as_of}, before the claim arrived on ${c.claim_arrived}`;
}

export function totalRecords(c: CaseContext): number {
  return c.sources.reduce((n, s) => n + s.count, 0);
}
