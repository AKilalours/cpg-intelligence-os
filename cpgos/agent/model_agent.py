"""The agent chooses its own next step: a model-chosen tool loop instead of today's fixed playbook.

Analogy: today's investigator (cpgos/agent/investigate.py) is a clerk following a checklist someone
else wrote -- if the store is missing, check promotions and POS; if the invoice reference doesn't
match, search for it; otherwise trust the engine. This module hands the clerk the same filing cabinet
(the same cpgos_agent role, the same tools) and lets a local model decide, claim by claim, which
drawer to open next, in what order, until it is ready to conclude.

Guardrails (docs/decisions.md 127): the model never touches the database. It only ever sees text this
module writes, built from Tools/Retriever results under the same read-only cpgos_agent role as today;
every tool call is executed by this code, never by the model. A model is never trusted to do
arithmetic (the same rule cpgos/documents/vlm.py states): "decide" never asks it for a dollar amount,
only for accept/dispute/request and why. The recoverable amount comes from whichever tool established
real support (promotion-and-POS arithmetic, or a found-and-consistent invoice's receipt or shipment);
otherwise, a dispute falls back to the engine's own number, and a dispute with no established support
at all on a claim the engine never decided is refused and turned into a request instead -- never an
invented figure.
"""

from __future__ import annotations

from decimal import Decimal

import psycopg

from cpgos.agent.investigate import REQUESTS, Finding
from cpgos.agent.retrieval import Retriever, claim_query
from cpgos.agent.tools import Tools, price_drop_weeks
from cpgos.finance.deductions import _invoice_consistent, _iso_weeks, _kind, _verdict
from cpgos.llm.base import LLMError, LLMRequest, Provider
from cpgos.money import Money

MODEL_AGENT_VERSION = "model-agent-1.0.0"
MAX_STEPS = 5   # a safe, finite bound; exhausting it without a decision falls back to a request

TOOL_NAMES = ("promotions", "pos", "invoice", "earlier_claims", "retrieval")

SYSTEM = (
    "You are an accounts-receivable analyst investigating one deduction claim for a consumer-goods "
    "supplier. You cannot change any record. You may call these tools, in any order, as many times as "
    "you need, or decide:\n"
    "- promotions: promotion agreements on file for this item (store, dates, allowance per unit).\n"
    "- pos: the retailer's weekly sales and shelf price for a store and this item; needs a store.\n"
    "- invoice: look up the invoice this claim's own reference names, checked for whether it is really "
    "consistent with the claim (same store, the claimed item is really a line on it, timing, amount).\n"
    "- earlier_claims: dollars already taken by other claims against the same promotion or invoice.\n"
    "- retrieval: search the evidence on file by text, for when a key (a store, an invoice reference) "
    "is missing or does not match exactly.\n"
    "- decide: conclude. Give action (accept, dispute, or request) and, if request, which document.\n"
    "Never invent a dollar amount yourself; the tools already compute what is supported. Investigate "
    "only as much as the claim needs -- a clean claim often needs no tool call before you decide, and "
    "promotions or pos cannot help a claim with no item and period on file (shortage and late-fee "
    "claims): try invoice first for those. For a scan-back claim with no store, check promotions "
    "before pos -- pos needs promotions' candidate stores first. Never call the same tool again if it "
    "already told you it could not help and nothing new is known since. You have at most 5 tool calls "
    "total; decide once you have enough, and always decide by the last one. Respond with a JSON object "
    "only. \"why\" is one short phrase, under 15 words."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "next": {"type": "string", "enum": [*TOOL_NAMES, "decide"]},
        "why": {"type": "string"},
        "action": {"type": "string", "enum": ["accept", "dispute", "request"]},
        "request": {"type": "string"},
    },
    "required": ["next", "why"],
}


def _build_prompt(c: dict, context_line: str, transcript: list[str]) -> str:
    claim_line = (f"Claim: code {c['code']} ({c['raw_reason']}), amount ${c['amount']}, "
                 f"store {c['store_id'] or 'unknown'}, SKU {c['sku_id'] or 'none'}, "
                 f"period {c['period_start'] or '?'} to {c['period_end'] or '?'}, "
                 f"claimed units {c['claimed_units'] or 'unknown'}, invoice reference {c.get('raw_invoice_ref') or 'none'}.")
    steps = "\n".join(transcript) if transcript else "(none yet)"
    return f"{claim_line}\n{context_line}\n\nTool calls so far:\n{steps}\n\nWhat should happen next?"


def _run_promotions(t: Tools, c: dict, ctx: dict) -> str:
    if not (c["sku_id"] and c["period_start"] and c["period_end"]):
        return "this claim has no item and period on file to look up a promotion by; try invoice instead."
    promos = t.promotions(c["partner_id"], c["sku_id"], c["period_start"], c["period_end"])
    ctx["promotions"] = promos
    if c["store_id"]:
        ctx.setdefault("store", c["store_id"])
        here = [p for p in promos if p["store_id"] == c["store_id"]]
        return (f"{len(here)} promotion(s) on file at this store for this item and period." if here
               else "no promotion on file at this store for this item and period.")
    stores = sorted({p["store_id"] for p in promos})
    ctx["candidate_stores"] = stores
    if len(stores) == 1:
        ctx["store"] = stores[0]
        return f"store {stores[0]} is the only store that ran a promotion for this item then."
    if not stores:
        return "no store ran a promotion for this item in this period."
    return f"{len(stores)} stores ran a promotion for this item then; pos can show which store's sales match the claimed units."


def _run_pos(t: Tools, c: dict, ctx: dict) -> str:
    if not (c["sku_id"] and c["period_start"] and c["period_end"]):
        return "this claim has no item and period on file to look up POS by; try invoice instead."
    store = ctx.get("store") or c["store_id"]
    candidates = ctx.get("candidate_stores")
    if not store and candidates and c["claimed_units"]:
        match = []
        for st in candidates:
            weeks = t.pos_weeks(st, c["sku_id"], c["period_start"], c["period_end"])
            here = [p for p in ctx.get("promotions", []) if p["store_id"] == st]
            sold = sum(int(w["units"]) for w in weeks
                       if any(max(p["start_date"], c["period_start"]) <= w["week_start"] <=
                              min(p["end_date"], c["period_end"]) for p in here))
            if sold == int(c["claimed_units"]):
                match.append(st)
        if len(match) == 1:
            ctx["store"] = match[0]
            return f"of {len(candidates)} candidate stores, only store {match[0]}'s POS shows the claimed {c['claimed_units']} units."
        return f"{len(match)} of {len(candidates)} candidate stores' POS show the claimed units: still ambiguous."
    if not store:
        return "no store known yet; try promotions first."
    weeks = t.pos_weeks(store, c["sku_id"], c["period_start"], c["period_end"])
    prices = t.shelf_prices(store, c["sku_id"], c["period_start"], c["period_end"])
    drops = price_drop_weeks(prices, c["period_start"], c["period_end"])
    ctx["pos_weeks"], ctx["drops"] = weeks, drops
    here = [p for p in ctx.get("promotions", []) if p["store_id"] == store]
    if not here:
        return f"{len(weeks)} POS weeks on file; {len(drops)} promotion-level price-drop week(s) (<=90% of the trailing high)."
    expected = sum(_iso_weeks(max(p["start_date"], c["period_start"]), min(p["end_date"], c["period_end"])) for p in here)
    if len(weeks) < expected:
        return f"only {len(weeks)} of {expected} expected POS weeks on file: incomplete."
    earned, parts = Decimal(0), []
    for p in here:
        lo, hi = max(p["start_date"], c["period_start"]), min(p["end_date"], c["period_end"])
        units = sum(int(w["units"]) for w in weeks if lo <= w["week_start"] <= hi)
        earned += Decimal(p["allowance_per_unit"]) * units
        parts.append({"promotion_id": p["promotion_id"], "allowance_per_unit": str(p["allowance_per_unit"]), "pos_units": units})
    taken = t.accepted_against([p["promotion_id"] for p in here], c["claim_number"])
    support = max(earned.quantize(Decimal("0.01")) - taken, Decimal(0))
    ctx["computed_support"] = support
    ctx.setdefault("calculation_ids", []).append(
        t.record("model_agent_scan_back_support", {"deduction_id": c["deduction_id"], "store": store, "promotions": parts,
                                                    "already_accepted": str(taken), "amount": str(c["amount"])}, support))
    return f"{len(weeks)} POS weeks; computed support ${support} from the promotion(s) on file."


def _run_invoice(t: Tools, c: dict, ctx: dict) -> str:
    inv = t.invoice_lookup(c["partner_id"], c.get("raw_invoice_ref"))
    if inv is None:
        return "no invoice matches this claim's own reference exactly."
    kind = _kind(c["code"], c["raw_reason"])
    terms = {"late_shipment_fee": str(t.trade_term(c["partner_id"], "late_shipment_fee") or 0)}
    ok, why = _invoice_consistent(t.conn, (inv["invoice_id"], inv["invoice_number"], inv["store_id"], inv["invoice_date"]),
                                  kind, c["store_id"], c["sku_id"], Decimal(c["amount"]), c["deduction_date"], terms)
    ctx["invoice"] = inv
    if not ok:
        return f"found invoice {inv['invoice_number']}, but it looks inconsistent with the claim: {why}."
    if kind == "shortage":
        line = t.invoice_line(inv["invoice_id"], c["sku_id"])
        if line is None or line["units_received"] is None:
            return f"found invoice {inv['invoice_number']} (consistent), but its receipt is not on file."
        short = max(int(line["quantity"]) - int(line["units_received"]), 0)
        taken = t.accepted_against_invoice(inv["invoice_id"], c["claim_number"])
        support = max(Money.of(line["unit_price"]).times(short).amount - taken, Decimal(0))
        kind_calc, inputs = "model_agent_shortage_support", {"deduction_id": c["deduction_id"], "invoice_id": inv["invoice_id"],
                                                              "shipped": int(line["quantity"]), "received": int(line["units_received"]),
                                                              "already_accepted": str(taken), "amount": str(c["amount"])}
    else:
        ship = t.shipment(inv["invoice_id"])
        if ship is None or ship["delivered_date"] is None:
            return f"found invoice {inv['invoice_number']} (consistent), but its delivery date is not on file."
        fee = t.trade_term(c["partner_id"], "late_shipment_fee") or Decimal(0)
        taken = t.accepted_against_invoice(inv["invoice_id"], c["claim_number"])
        earned = fee if ship["delivered_date"] > ship["scheduled_date"] else Decimal(0)
        support = max(earned - taken, Decimal(0))
        kind_calc, inputs = "model_agent_late_fee_support", {"deduction_id": c["deduction_id"], "invoice_id": inv["invoice_id"],
                                                              "scheduled": str(ship["scheduled_date"]), "delivered": str(ship["delivered_date"]),
                                                              "already_accepted": str(taken), "amount": str(c["amount"])}
    ctx["computed_support"] = support
    ctx.setdefault("calculation_ids", []).append(t.record(kind_calc, inputs, support))
    return f"found invoice {inv['invoice_number']} (consistent); it supports ${support}."


def _run_earlier_claims(t: Tools, c: dict, ctx: dict) -> str:
    if ctx.get("invoice"):
        taken = t.accepted_against_invoice(ctx["invoice"]["invoice_id"], c["claim_number"])
        return f"${taken} already taken by earlier claims against the same invoice."
    here = [p for p in ctx.get("promotions", []) if p["store_id"] == ctx.get("store")]
    if here:
        taken = t.accepted_against([p["promotion_id"] for p in here], c["claim_number"])
        return f"${taken} already taken by earlier claims against the same promotion(s)."
    return "nothing to check yet; look at promotions or the invoice first."


def _run_retrieval(t: Tools, c: dict, retriever: Retriever, ctx: dict) -> str:
    kind = _kind(c["code"], c["raw_reason"])
    kinds = {"promotion"} if kind == "scan_back" else {"invoice"}
    hits = retriever.search(claim_query(c), top_k=3, kinds=kinds, query_ref=c.get("raw_invoice_ref"))
    if not hits:
        return "nothing found."
    if kind == "scan_back" and not c["store_id"]:
        cand = sorted({h.card.meta["store_id"] for h in hits if h.card.meta.get("sku_id") == c["sku_id"]
                      and h.card.meta["start"] <= c["period_end"] and h.card.meta["end"] >= c["period_start"]})
        if len(cand) == 1:
            ctx["store"] = cand[0]
    return "; ".join(f"{h.card.text[:90]} (confidence {round(h.score, 2)})" for h in hits)


def _run_tool(name: str, t: Tools, c: dict, retriever: Retriever, ctx: dict) -> str:
    if name == "promotions":
        return _run_promotions(t, c, ctx)
    if name == "pos":
        return _run_pos(t, c, ctx)
    if name == "invoice":
        return _run_invoice(t, c, ctx)
    if name == "earlier_claims":
        return _run_earlier_claims(t, c, ctx)
    return _run_retrieval(t, c, retriever, ctx)


def _finalize(f: Finding, c: dict, action: str, why: str, request_doc: str | None, ctx: dict) -> Finding:
    f.calculation_ids = ctx.get("calculation_ids", [])
    if action not in ("accept", "dispute", "request"):
        action = "request"
    if action == "request":
        f.action = "request"
        f.request = (request_doc or "").strip() or REQUESTS.get(f.engine_rule, "the retailer's backup for this claim")
        f.reason = why or "more evidence is needed before deciding"
        return f
    support = ctx.get("computed_support")
    if support is not None:
        verdict, recoverable = _verdict(Decimal(c["amount"]), support)
        f.recoverable = recoverable
        f.action = "accept" if verdict == "valid" else "dispute"
        f.reason = why or (f"supported (${support}) once the evidence was confirmed" if f.action == "accept"
                           else f"not supported (${support} of ${c['amount']}) even once confirmed")
        return f
    if action == "accept":
        f.action, f.reason, f.recoverable = "accept", why or "the evidence supports the claim in full", Decimal(0)
        return f
    if f.engine_verdict == "needs_evidence":
        # The engine never computed a number for this claim, and the loop never established one either:
        # disputing now would invent a figure. Ask instead (docs/decisions.md 127).
        f.action = "request"
        f.request = REQUESTS.get(f.engine_rule, "the retailer's backup for this claim")
        f.reason = "no support was established for a dispute; asking instead of inventing a number"
        return f
    f.action = "dispute"               # falls back to the engine's own recoverable_amount, already on f
    f.reason = why or "the evidence does not support it"
    return f


def _one_model(t: Tools, did: int, provider: Provider, retriever: Retriever) -> Finding:
    """One claim, traced as a parent span over every model step (docs/decisions.md 135)."""
    from cpgos import tracing
    with tracing.span("agent.claim", kind="AGENT", **{"cpgos.agent_version": MODEL_AGENT_VERSION,
                                                       "cpgos.deduction_id": did}) as s:
        f = _one_model_steps(t, did, provider, retriever)
        tracing.annotate(s, **{"cpgos.claim_number": f.claim_number, "cpgos.engine_verdict": f.engine_verdict,
                               "cpgos.action": f.action, "cpgos.tool_calls": [c["tool"] for c in f.tool_calls],
                               "cpgos.steps": len(f.tool_calls), "output.value": f.reason})
        return f


def _one_model_steps(t: Tools, did: int, provider: Provider, retriever: Retriever) -> Finding:
    c, e = t.claim(did), t.engine_assessment(did)
    verdict, rule, ev = e["verdict"], e["rule"], e["evidence"] or {}
    f = Finding(did, c["claim_number"], verdict, rule, "accept", "", Decimal(e["recoverable_amount"]))
    if verdict == "valid":
        f.action, f.reason = "accept", "the evidence supports the claim in full"
        return f

    earlier = ev.get("earlier_claims") or []
    context_line = (f"Engine already found: verdict {verdict}, rule {rule}" +
                    (f"; already claimed earlier on {', '.join(earlier)}" if earlier else "") + ".")
    ctx: dict = {}
    transcript: list[str] = []
    for _ in range(MAX_STEPS):
        prompt = _build_prompt(c, context_line, transcript)
        req = LLMRequest(system=SYSTEM, prompt=prompt, json_schema=SCHEMA, temperature=0, max_tokens=220, seed=0)
        try:
            r = provider.complete(req)
        except LLMError:
            break
        choice = r.data or {}
        next_step = choice.get("next")
        why = (choice.get("why") or "").strip()
        if next_step == "decide" or next_step not in TOOL_NAMES:
            return _finalize(f, c, choice.get("action", ""), why, choice.get("request"), ctx)
        summary = _run_tool(next_step, t, c, retriever, ctx)
        f.tool_calls.append({"tool": next_step, "why": why, "rows": None})
        transcript.append(f"{len(transcript) + 1}. {next_step} -> {summary}")
    # Out of steps (or the provider failed) before the model said "decide": if a tool call already
    # established real support, use it rather than discard it -- _finalize decides accept vs. dispute
    # from that support regardless of the placeholder action passed here (docs/decisions.md 127).
    if ctx.get("computed_support") is not None:
        return _finalize(f, c, "dispute", "ran out of exploration steps, but a tool call had already found support", None, ctx)
    f.calculation_ids = ctx.get("calculation_ids", [])
    f.action, f.request = "request", REQUESTS.get(rule, "the retailer's backup for this claim")
    f.reason = "the model-chosen tool loop could not reach a confident decision in time"
    return f


def investigate_with_model(conn: psycopg.Connection, provider: Provider, retriever: Retriever,
                           deduction_ids: list[int] | None = None) -> list[Finding]:
    """Investigate claims as the agent role, letting the model choose which tool to call next instead
    of a fixed playbook. A claim the engine already finds valid is accepted immediately -- there is no
    choice to make there, and both this and today's agent agree trivially, so no model call is spent
    on it (docs/decisions.md 127)."""
    out = []
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        ids = deduction_ids or [r[0] for r in conn.execute(
            """SELECT DISTINCT d.deduction_id FROM observed.deduction d JOIN deduction_assessment a USING (deduction_id)
               ORDER BY 1""")]
        for did in ids:
            t = Tools(conn)
            out.append(_one_model(t, did, provider, retriever))
    return out
