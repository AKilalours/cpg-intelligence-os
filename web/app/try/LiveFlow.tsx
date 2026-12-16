"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Notice } from "@/components/ui";
import { money } from "@/lib/format";
import {
  boxStyle, EDITABLE, errorText, KEY_FIELDS, LABEL, liveBase, parseSaved, pctText, reasons, remember, SAVED_KEY,
  STATUS, type LiveResult, type Sample, type Saved,
} from "@/lib/live";
import { docImage, PUBLIC } from "@/lib/snapshot";

const API = liveBase(process.env.NEXT_PUBLIC_CPGOS_LIVE_API, PUBLIC);
// The published sample image; the server knows it by its bytes and pairs it with its sample payment.
const sampleSrc = (s: Sample) => docImage(s.document_id);

type Phase = "idle" | "waking" | "reading" | "saving";

async function call<T>(path: string, init?: RequestInit): Promise<{ ok: true; data: T } | { ok: false; error: string }> {
  try {
    const r = await fetch(`${API}${path}`, init);
    const body = await r.json().catch(() => null);
    return r.ok ? { ok: true, data: body as T } : { ok: false, error: errorText(r.status, body) };
  } catch {
    return { ok: false, error: errorText(0, null) };
  }
}

// The free server sleeps when idle; the first request wakes it. Ask the cheap health route until it answers.
async function wake(onWaiting: () => void): Promise<boolean> {
  for (let i = 0; i < 30; i++) {
    try {
      const r = await fetch(`${API}/live/health`, { cache: "no-store" });
      if (r.ok) return true;
    } catch { /* still starting */ }
    if (i === 0) onWaiting();
    await new Promise((res) => setTimeout(res, 4000));
  }
  return false;
}

function Steps({ at }: { at: number }) {
  const names = ["Choose", "Read", "Match", "Saved"];
  return (
    <ol className="mb-6 flex flex-wrap gap-2 text-sm" aria-label="Steps">
      {names.map((n, i) => (
        <li key={n} className={"flex items-center gap-2 rounded-full border px-3 py-1 " +
          (i < at ? "border-leaf bg-leaf text-white" : i === at ? "border-forest bg-sheet font-semibold" : "border-rule text-muted")}>
          <span className="font-figure tabular-nums">{i + 1}</span>{n}
        </li>
      ))}
    </ol>
  );
}

export function LiveFlow() {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [result, setResult] = useState<LiveResult | null>(null);
  const [image, setImage] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<Saved[]>([]);
  const [drag, setDrag] = useState(false);
  const token = useRef<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setSaved(parseSaved(localStorage.getItem(SAVED_KEY)));
    if (API) void call<{ samples: Sample[] }>("/live/samples").then((r) => r.ok && setSamples(r.data.samples));
  }, []);

  const keep = useCallback((res: LiveResult, label: string) => {
    if (!res.token) return;
    token.current = res.token;
    const next = remember(parseSaved(localStorage.getItem(SAVED_KEY)),
                          { id: res.upload_id, token: res.token, label, at: res.created_at });
    localStorage.setItem(SAVED_KEY, JSON.stringify(next));
    setSaved(next);
  }, []);

  const send = useCallback(async (blob: Blob, label: string, preview: string) => {
    setError(null); setResult(null); setImage(preview);
    const type = blob.type === "image/png" || blob.type === "image/jpeg" ? blob.type : "application/octet-stream";
    if (!(await wake(() => setPhase("waking")))) { setPhase("idle"); setError(errorText(0, null)); return; }
    setPhase("reading");
    const r = await call<LiveResult>("/live/invoices", { method: "POST", body: blob, headers: { "Content-Type": type } });
    setPhase("idle");
    if (!r.ok) { setError(r.error); return; }
    keep(r.data, label);
    setResult(r.data);
  }, [keep]);

  const pickSample = useCallback(async (s: Sample) => {
    const src = sampleSrc(s);
    const r = await fetch(src).catch(() => null);
    if (!r?.ok) { setError("That sample image could not be loaded."); return; }
    await send(await r.blob(), s.title, src);
  }, [send]);

  const pickFile = useCallback((f: File | undefined) => {
    if (!f) return;
    void send(f, f.name.slice(0, 40), URL.createObjectURL(f));
  }, [send]);

  const reopen = useCallback(async (s: Saved) => {
    setError(null);
    if (!(await wake(() => setPhase("waking")))) { setPhase("idle"); setError(errorText(0, null)); return; }
    setPhase("idle");
    const r = await call<LiveResult>(`/live/invoices/${s.id}`, { headers: { "X-Result-Token": s.token } });
    if (!r.ok) { setError(r.error); return; }
    token.current = s.token;
    setImage(null);
    setResult(r.data);
  }, []);

  const post = useCallback(async (path: string, body: unknown) => {
    if (!result || !token.current) return;
    setPhase("saving"); setError(null);
    const r = await call<LiveResult>(`/live/invoices/${result.upload_id}/${path}`, {
      method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-Result-Token": token.current },
    });
    setPhase("idle");
    if (!r.ok) { setError(r.error); return; }
    setResult(r.data);
  }, [result]);

  if (!API) {
    return (
      <Notice kind="planned" title="The live server is not connected to this copy yet">
        Every other page here is a recorded snapshot. This one needs the running API.
      </Notice>
    );
  }

  const busy = phase !== "idle";
  const at = result ? (result.match ? 3 : 2) : busy ? 1 : 0;

  return (
    <div>
      <Steps at={at} />
      {error ? <div className="mb-4"><Notice kind="error" title="Not done">{error}</Notice></div> : null}

      {!result && !busy ? (
        <div className="grid gap-6 md:grid-cols-[2fr_1fr]">
          <div>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {samples.map((s) => (
                <button key={s.key} type="button" onClick={() => void pickSample(s)}
                        className="group overflow-hidden rounded-xl border border-rule bg-sheet text-left transition hover:border-forest">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={sampleSrc(s)} alt="" className="h-36 w-full object-cover object-top" />
                  <span className="block px-3 py-2 text-sm leading-snug">{s.title}</span>
                </button>
              ))}
              {samples.length === 0 ? <p className="text-sm text-muted">Loading samples…</p> : null}
            </div>
          </div>
          <div
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); pickFile(e.dataTransfer.files[0]); }}
            className={"flex min-h-48 flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center " +
              (drag ? "border-forest bg-sheet" : "border-rule")}>
            <p className="font-serif text-xl">Your own invoice</p>
            <p className="mt-1 text-sm text-muted">PNG or JPEG, up to 3 MB</p>
            <button type="button" onClick={() => input.current?.click()}
                    className="mt-4 rounded-lg bg-forest px-4 py-2 text-sm text-paper">Choose a file</button>
            <input ref={input} type="file" accept="image/png,image/jpeg" className="hidden"
                   onChange={(e) => pickFile(e.target.files?.[0])} />
            <p className="mt-4 text-xs text-muted">Only what is read is saved, for 7 days. The image is not stored.</p>
          </div>
        </div>
      ) : null}

      {busy && !result ? (
        <div className="flex items-center gap-4 rounded-xl border border-rule bg-sheet p-5" role="status">
          {image ? <img src={image} alt="" className="h-28 rounded border border-rule" /> : null}
          <div>
            <p className="font-semibold">{phase === "waking" ? "Starting the server" : "Reading the invoice"}</p>
            <p className="text-sm text-muted">
              {phase === "waking" ? "It sleeps when idle and takes about a minute to wake." : "OCR, then the learned rules."}
            </p>
          </div>
        </div>
      ) : null}

      {result ? <ResultView r={result} image={image} busy={busy} post={post}
                            restart={() => { setResult(null); setImage(null); setError(null); }} /> : null}

      {saved.length > 0 && !busy ? (
        <div className="mt-10">
          <p className="mb-2 text-sm text-muted">Saved in this browser</p>
          <div className="flex flex-wrap gap-2">
            {saved.map((s) => (
              <button key={s.id} type="button" onClick={() => void reopen(s)}
                      className={"rounded-full border px-3 py-1 text-sm " +
                        (result?.upload_id === s.id ? "border-forest bg-forest text-paper" : "border-rule bg-sheet")}>
                #{s.id} {s.label}
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ResultView({ r, image, busy, post, restart }: {
  r: LiveResult; image: string | null; busy: boolean;
  post: (path: string, body: unknown) => Promise<void>; restart: () => void;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const m = r.match;
  const st = m ? STATUS[m.status] : null;
  const fields = KEY_FIELDS.map((k) => r.fields.find((f) => f.field === k)).filter((f) => f !== undefined);
  const currency = m?.invoice.currency ?? "USD";

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div>
        {image ? (
          <div className="relative overflow-hidden rounded-xl border border-rule bg-sheet">
            <img src={image} alt="The invoice that was read" className="block w-full" />
            {fields.map((f) => {
              const s = boxStyle(f.bbox);
              return s ? (
                <span key={f.field} style={s} className={"pointer-events-none absolute rounded-sm border-2 transition " +
                  (hover === f.field ? "border-forest bg-tag/40" : "border-sky/70")} />
              ) : null;
            })}
          </div>
        ) : (
          <div className="rounded-xl border border-rule bg-sheet p-5 text-sm text-muted">
            Saved result #{r.upload_id}. The image is not kept.
          </div>
        )}
        <dl className="mt-3 grid grid-cols-3 gap-2 text-xs text-muted">
          <div><dt>Layout</dt><dd className="text-ink">{r.layout.known ? "Seen before" : "New"}</dd></div>
          <div><dt>Read in</dt><dd className="text-ink tabular-nums">{r.read.seconds}s</dd></div>
          <div><dt>Kept until</dt><dd className="text-ink">{r.expires_at.slice(0, 10)}</dd></div>
        </dl>
      </div>

      <div className="space-y-6">
        <section className="rounded-xl border border-rule bg-sheet">
          <h2 className="border-b border-rule px-4 py-3 text-lg">Read</h2>
          <ul>
            {fields.map((f) => (
              <FieldRow key={f.field} f={f} busy={busy} onHover={setHover}
                        missing={m?.invoice.missing.includes(f.field) ?? false}
                        onFix={(v) => post("corrections", { field: f.field, value: v })} />
            ))}
          </ul>
        </section>

        {m && st ? (
          <section className="rounded-xl border border-rule bg-sheet">
            <div className="flex items-center justify-between gap-4 border-b border-rule px-4 py-3">
              <h2 className="text-lg">Match</h2>
              <span className={`rounded-full px-3 py-1 text-sm font-semibold ${st.tone}`}>{st.label}</span>
            </div>
            <p className="px-4 pt-3 text-sm text-muted">{st.next}</p>
            <ul className="divide-y divide-rule">
              {m.payments.map((p) => (
                <li key={p.payment_line_id} className="grid grid-cols-[auto_1fr] items-center gap-4 px-4 py-3">
                  <div className={"grid h-14 w-14 place-items-center rounded-full font-figure text-lg tabular-nums " +
                    (p.decision === "auto" ? "bg-leaf text-white" : "bg-tag text-ink")}>{pctText(p.confidence)}</div>
                  <div>
                    <p className="font-semibold tabular-nums">
                      {money(p.net, currency)} <span className="font-normal text-muted">on {p.payment_date}</span>
                    </p>
                    <p className="text-sm">
                      Ref <span className="font-mono">{p.reference ?? "none"}</span>
                      {Number(p.deduction) > 0 ? <> · {money(p.deduction, currency)} {p.code ?? "deducted"}</> : null}
                      <span className="text-muted"> · {p.source === "sample" ? "sample remittance" : "added by you"}</span>
                    </p>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {reasons(p.explanation).map((c) => (
                        <span key={c} className="rounded bg-paper px-2 py-0.5 text-xs">{c}</span>
                      ))}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
            <AddPayment busy={busy} invoice={m.invoice} onAdd={(b) => post("payments", b)} />
          </section>
        ) : null}

        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="rounded-full bg-leaf px-3 py-1 text-white">Saved as #{r.upload_id}</span>
          {m ? <span className="text-muted">{m.runs} {m.runs === 1 ? "run" : "runs"} kept</span> : null}
          <button type="button" onClick={restart} className="ml-auto rounded-lg border border-rule bg-sheet px-3 py-1.5">
            Another invoice
          </button>
        </div>
        <p className="text-xs text-muted">{r.read.extractor_version} · {m?.engine_version}</p>
      </div>
    </div>
  );
}

function FieldRow({ f, busy, missing, onHover, onFix }: {
  f: LiveResult["fields"][number]; busy: boolean; missing: boolean;
  onHover: (k: string | null) => void; onFix: (v: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(missing);
  const [v, setV] = useState("");
  useEffect(() => setOpen(missing), [missing]);
  return (
    <li className="border-b border-rule px-4 py-2 last:border-0" onMouseEnter={() => onHover(f.field)}
        onMouseLeave={() => onHover(null)}>
      <div className="flex items-baseline gap-3">
        <span className="w-32 shrink-0 text-sm text-muted">{LABEL[f.field] ?? f.field}</span>
        <span className={"font-mono " + (f.value ? "" : "text-debit")}>{f.value ?? "not found"}</span>
        {f.source === "person" ? <span className="rounded bg-tag px-1.5 text-xs">typed</span> : null}
        {EDITABLE.has(f.field) && !open ? (
          <button type="button" onClick={() => setOpen(true)} className="ml-auto text-xs text-forest underline">Fix</button>
        ) : null}
      </div>
      {open ? (
        <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (v.trim()) void onFix(v); }}>
          <input value={v} onChange={(e) => setV(e.target.value)} maxLength={80} aria-label={LABEL[f.field]}
                 placeholder={f.kind === "date" ? "2024-03-31" : f.kind === "money" ? "1250.00" : ""}
                 className="min-w-0 flex-1 rounded-lg border border-rule px-2 py-1 font-mono text-sm" />
          <button disabled={busy} className="rounded-lg bg-forest px-3 py-1 text-sm text-paper disabled:opacity-50">Match again</button>
        </form>
      ) : null}
    </li>
  );
}

function AddPayment({ busy, invoice, onAdd }: {
  busy: boolean; invoice: NonNullable<LiveResult["match"]>["invoice"]; onAdd: (b: unknown) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState(invoice.total ?? "");
  const [reference, setReference] = useState(invoice.invoice_number ?? "");
  const [date, setDate] = useState(invoice.invoice_date ?? "");
  const [deduction, setDeduction] = useState("");
  if (!open) {
    return (
      <div className="border-t border-rule px-4 py-3">
        <button type="button" onClick={() => setOpen(true)} className="text-sm text-forest underline">
          Add a payment you expect
        </button>
      </div>
    );
  }
  return (
    <form className="grid grid-cols-2 gap-2 border-t border-rule px-4 py-3 text-sm sm:grid-cols-5"
          onSubmit={(e) => {
            e.preventDefault();
            void onAdd({ amount, reference: reference || null, payment_date: date, deduction: deduction || null });
          }}>
      <label className="flex flex-col gap-1">Amount
        <input value={amount} onChange={(e) => setAmount(e.target.value)} required maxLength={20}
               className="rounded-lg border border-rule px-2 py-1 font-mono" /></label>
      <label className="flex flex-col gap-1">Reference
        <input value={reference} onChange={(e) => setReference(e.target.value)} maxLength={40}
               className="rounded-lg border border-rule px-2 py-1 font-mono" /></label>
      <label className="flex flex-col gap-1">Paid on
        <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required
               className="rounded-lg border border-rule px-2 py-1" /></label>
      <label className="flex flex-col gap-1">Deduction
        <input value={deduction} onChange={(e) => setDeduction(e.target.value)} maxLength={20} placeholder="0.00"
               className="rounded-lg border border-rule px-2 py-1 font-mono" /></label>
      <button disabled={busy} className="self-end rounded-lg bg-forest px-3 py-1.5 text-paper disabled:opacity-50">
        Match again
      </button>
    </form>
  );
}
