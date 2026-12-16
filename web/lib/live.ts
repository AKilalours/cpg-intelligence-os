// The live upload-to-match flow (docs/decisions.md 145): types and pure helpers for app/try. The page talks to
// the live API (cpgos/api/live.py), a separate server from the read-only snapshot the rest of the public app uses.

export type Field = {
  field: string; kind: string; value: string | null; source: "rules" | "person" | null; read: string | null;
  raw_text: string | null; bbox: number[] | null; path: string | null;
};
export type Payment = {
  payment_line_id: number; source: "sample" | "visitor"; sample_key: string | null; payment_date: string;
  gross: string; deduction: string; net: string; reference: string | null; code: string | null;
  decision: "auto" | "review"; method: string; confidence: number; explanation: Record<string, unknown>;
};
export type MatchStatus = "matched" | "review" | "unmatched" | "needs_fields";
export type LiveResult = {
  upload_id: number; sample_key: string | null; created_at: string; expires_at: string;
  image: { mime_type: string; bytes: number; width: number; height: number };
  layout: { known: boolean; key: string | null; distance: number | null };
  read: { extractor_version: string; rules_model_id: number; seconds: number; flow: string };
  fields: Field[];
  match: null | {
    status: MatchStatus; engine_version: string; created_at: string; runs: number; payments: Payment[];
    invoice: { invoice_number: string | null; invoice_date: string | null; total: string | null;
               currency: string | null; total_from: string; missing: string[] };
  };
  added_payments: Omit<Payment, "source" | "sample_key" | "decision" | "method" | "confidence" | "explanation">[];
  token?: string;
};
export type Sample = { key: string; document_id: number; image: string; scenario: string; title: string };

// The four values the match runs on, in the order a person reads an invoice.
export const KEY_FIELDS = ["invoice_number", "invoice_date", "total", "currency"] as const;
export const EDITABLE = new Set<string>(KEY_FIELDS);
export const LABEL: Record<string, string> = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", total: "Total", currency: "Currency",
  amount_due: "Amount due", due_date: "Due date", po_number: "PO number", seller_name: "Seller", buyer_name: "Buyer",
  subtotal: "Subtotal", tax: "Tax", discount: "Discount", total_in_words: "Total in words",
};

export function liveBase(env: string | undefined, isPublic: boolean): string | null {
  const v = (env ?? "").trim().replace(/\/+$/, "");
  if (v) return v.startsWith("https://") || v.startsWith("http://localhost") || v.startsWith("http://127.0.0.1") ? v : null;
  return isPublic ? null : "http://localhost:8200";
}

export const STATUS: Record<MatchStatus, { label: string; tone: string; next: string }> = {
  matched: { label: "Paid", tone: "bg-leaf text-white", next: "Matched and posted without a person." },
  review: { label: "Check", tone: "bg-tag text-ink", next: "A likely payment, sent to a person to confirm." },
  unmatched: { label: "No payment yet", tone: "bg-paper text-ink", next: "Nothing in the remittance pays this invoice." },
  needs_fields: { label: "Needs a value", tone: "bg-debit text-white", next: "Type the missing value to match it." },
};

// The engine's explanation as short chips, in a fixed order.
export function reasons(e: Record<string, unknown>): string[] {
  const name: [string, string][] = [["reference", "Reference"], ["amount", "Amount"], ["short_pay", "Deduction"],
    ["caution", "Careful"], ["conflict", "Conflict"]];
  return name.filter(([k]) => k in e).map(([k, l]) => `${l}: ${String(e[k])}`);
}

export function pctText(x: number): string {
  return `${Math.round(x * 100)}%`;
}

// A box in page fractions as CSS percentages for an overlay on the image.
export function boxStyle(b: number[] | null): Record<string, string> | null {
  if (!b || b.length !== 4 || b.some((v) => !Number.isFinite(v))) return null;
  const [x0, y0, x1, y1] = b.map((v) => Math.min(1, Math.max(0, v)));
  if (x1 <= x0 || y1 <= y0) return null;
  const p = (v: number) => `${(v * 100).toFixed(2)}%`;
  return { left: p(x0), top: p(y0), width: p(x1 - x0), height: p(y1 - y0) };
}

// Results this browser saved: the key that opens a result stays in this browser only.
export type Saved = { id: number; token: string; label: string; at: string };
export const SAVED_KEY = "cpgos-live-results";
export const SAVED_MAX = 6;

export function remember(list: Saved[], item: Saved): Saved[] {
  return [item, ...list.filter((s) => s.id !== item.id)].slice(0, SAVED_MAX);
}

export function parseSaved(raw: string | null): Saved[] {
  try {
    const v = JSON.parse(raw ?? "[]");
    return Array.isArray(v)
      ? v.filter((s) => s && Number.isInteger(s.id) && typeof s.token === "string" && typeof s.label === "string")
          .slice(0, SAVED_MAX)
      : [];
  } catch {
    return [];
  }
}

export function errorText(status: number, body: unknown): string {
  const m = body && typeof body === "object" && "message" in body ? String((body as { message: unknown }).message) : "";
  if (m) return m;
  if (status === 0) return "The server did not answer. It may be starting; try again in a minute.";
  return `The server answered ${status}.`;
}
