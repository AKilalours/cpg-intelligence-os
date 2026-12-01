type Rate = { k: number; n: number; rate: number | null; ci95: [number, number] | null };
type MethodScore = { method: string; n: number; precision: Rate; recall: Rate; review_rate: Rate };
type Example = { text: string; op: string; truth: string; matched: string | null; confidence: number | null; correct: boolean | null };
export type EntityReport = {
  report_id: number;
  body: { version: string; shipped: string; scores: Record<"name" | "code", Record<string, MethodScore>>;
          examples: Record<"name" | "code", Example[]> };
};

const METHOD_LABEL: Record<string, string> = {
  exact: "Exact match", normalized: "Normalized", ngram: "Character n-gram", embedding: "Embedding",
};
const OP_LABEL: Record<string, string> = {
  typo: "typo", drop_suffix: "dropped suffix", add_suffix: "added suffix", abbreviate: "abbreviation",
  swap_word_order: "word order", truncate_word: "dropped word", case_change: "case",
  transpose: "transposed", drop_separator: "dropped separator", truncate_char: "truncated",
  duplicate_char: "duplicated character",
};

function pct(r: Rate): string {
  return r.rate === null ? "n/a" : `${Math.round(r.rate * 1000) / 10}%`;
}

function MethodRow({ s, shipped }: { s: MethodScore; shipped: boolean }) {
  return (
    <div className={`grid grid-cols-[minmax(0,1fr)_5rem_5rem_5rem] items-center gap-3 rounded-lg px-3 py-2 text-sm ${shipped ? "bg-forest/10" : ""}`}>
      <span className="truncate">{METHOD_LABEL[s.method] ?? s.method}{shipped ? " (shipped)" : ""}</span>
      <span className="text-right tabular-nums">{pct(s.precision)}</span>
      <span className="text-right tabular-nums">{pct(s.recall)}</span>
      <span className="text-right tabular-nums text-muted">{pct(s.review_rate)}</span>
    </div>
  );
}

function Chip({ e }: { e: Example }) {
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg bg-paper px-3 py-2 text-sm">
      <span className="font-mono">{e.text}</span>
      <span className="text-xs text-muted">({OP_LABEL[e.op] ?? e.op})</span>
      {e.matched ? (
        <span className="rounded-full bg-forest/15 px-2 py-0.5 text-xs">
          matched to <span className="font-medium">{e.matched}</span>
          {e.confidence !== null ? ` · ${Math.round(e.confidence * 100)}%` : ""}
        </span>
      ) : (
        <span className="rounded-full bg-tag/30 px-2 py-0.5 text-xs text-muted">sent to a person</span>
      )}
    </div>
  );
}

// Fuzzy matching of retailer, distributor, and product-code variants to canonical records, scored
// once on held-out variants never used while choosing the method or its threshold (docs/decisions.md 129).
export function EntityProof({ r }: { r: EntityReport }) {
  const b = r.body;
  return (
    <section aria-label="Entity reconciliation" className="mb-14 rounded-3xl border border-rule bg-sheet p-6 md:p-10">
      <div className="mb-6 flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-3xl">Matching messy names and codes to canonical records</h2>
        <span className="text-sm text-muted">{b.version} · report {r.report_id}</span>
      </div>
      <p className="mb-6 text-sm text-muted">
        A retailer or distributor name rarely arrives spelled the same way twice; a SKU or item code is
        misread the way any printed code is. Four methods compared on held-out, disclosed variants
        (an abbreviation, a legal suffix, a swapped word order, a typo, a transposed character) of real
        retailer and distributor names and real product codes -- never tuned on the same variants they are
        scored on.
      </p>
      {(["name", "code"] as const).map((kind) => (
        <div key={kind} className="mb-6">
          <div className="mb-2 text-sm font-bold">{kind === "name" ? "Retailer and distributor names" : "Product codes"}</div>
          <div className="grid grid-cols-[minmax(0,1fr)_5rem_5rem_5rem] gap-3 px-3 text-xs text-muted">
            <span /><span className="text-right">Precision</span><span className="text-right">Recall</span><span className="text-right">To a person</span>
          </div>
          <div className="grid gap-1">
            {Object.values(b.scores[kind]).map((s) => <MethodRow key={s.method} s={s} shipped={s.method === b.shipped} />)}
          </div>
        </div>
      ))}
      <div className="grid gap-4 md:grid-cols-2">
        {(["name", "code"] as const).map((kind) => (
          <div key={kind}>
            <div className="mb-2 text-sm font-bold">{kind === "name" ? "Example retailer/distributor matches" : "Example product-code matches"}</div>
            <div className="grid gap-1.5">
              {b.examples[kind].map((e, i) => <Chip key={i} e={e} />)}
            </div>
          </div>
        ))}
      </div>
      <p className="mt-4 text-sm text-muted">
        No method reaches 100% precision on codes: a single-digit typo of one real SKU can land on a
        different real SKU. Not yet wired into a live decision; a scored, honest capability.
      </p>
    </section>
  );
}
