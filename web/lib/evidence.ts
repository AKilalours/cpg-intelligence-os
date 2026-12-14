// Self-contained (no imports), so both Next.js and the node test runner load it as is.

// Words that carry no meaning on their own. A record "matched" on "to" alone ranked second on a spoils claim
// (tester report, issue #50). The retriever itself is unchanged: it was scored as it is (decisions 123 to 125).
const STOP = new Set(["a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"]);

export function meaningful(terms: string[]): string[] {
  return terms.filter((t) => !STOP.has(t.toLowerCase()));
}

// Results that share at least one meaningful word with the claim are shown as evidence; the rest are folded away.
export function splitEvidence<T extends { matched_terms: string[] }>(results: T[]): { shown: T[]; other: T[] } {
  const shown: T[] = [], other: T[] = [];
  for (const r of results) (meaningful(r.matched_terms).length ? shown : other).push(r);
  return { shown, other };
}

export const isAssumedTerm = (text: string) => /\(source: assumption\)/.test(text);
