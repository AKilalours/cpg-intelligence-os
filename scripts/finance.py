"""Phase 2a commands: build the financial world, reconcile it, evaluate the engines.

Usage:
    python scripts/finance.py world       # build the real-anchored world from the loaded M5 Parquet (once per database)
    python scripts/finance.py reconcile   # cash application + deduction validation, written as cpgos_engine
    python scripts/finance.py evaluate    # replay both engines, score against eval.*, store the report
    python scripts/finance.py evidence    # hide or mis-key evidence realistically, once (see cpgos/finance/evidence.py)
    python scripts/finance.py restore-evidence  # repair records that evidence-1.0.0 altered (verified, all or nothing)
    python scripts/finance.py evidence-design   # evidence retrieval (123), California only: top-5 hit rate
    python scripts/finance.py evidence-score    # evidence retrieval (123), scored once on Texas and Wisconsin

No LLM is called by any of these except evidence-design and evidence-score, which embed the evidence
corpus with a local Ollama model ($0; `ollama pull nomic-embed-text`) and fail with a clear message if
Ollama is not running. Requires CPGOS_DATABASE_URL and a completed `make load-m5`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cpgos.preflight import require_packages  # noqa: E402  (stdlib only)

require_packages()

from cpgos.db import code_version, connect, database_url, migrate  # noqa: E402
from cpgos.finance import cashapp, deductions, evidence  # noqa: E402
from cpgos.finance.evaluate import phase2a_report, save_report  # noqa: E402
from cpgos.finance.world import WorldConfig, build_world, weekly_sales_from_parquet  # noqa: E402
from cpgos.ingest.reference import load_deduction_codes  # noqa: E402


def _parquet_dir() -> Path:
    found = sorted((ROOT / "data/processed/m5/real").glob("*/"))
    found = [p for p in found if any(p.glob("store_id=*"))]
    if not found:
        raise SystemExit("No real M5 Parquet found under data/processed/m5/real/. Run: make load-m5")
    if len(found) > 1:
        raise SystemExit(f"Several M5 Parquet versions found; keep one: {[p.name for p in found]}")
    return found[0]


def cmd_world(conn) -> int:
    if conn.execute("SELECT count(*) FROM dataset_version WHERE dataset_key = 'finance_world'").fetchone()[0]:
        print("A financial world already exists in this database. Nothing to do.")
        print("To regenerate, use a fresh database (one world per database keeps the answer key unambiguous).")
        return 0
    cfg = WorldConfig()
    t = time.time()
    pq = _parquet_dir()
    sales = weekly_sales_from_parquet(pq, cfg.weeks, cfg.n_skus, cfg.seed)
    load_deduction_codes(conn)
    rep = build_world(conn, sales, cfg, source_note=f"M5 parquet {pq.name}")
    print(json.dumps({"as_of": str(rep.as_of), "invoices": rep.invoices, "invoice_lines": rep.invoice_lines,
                      "promotions": rep.promotions, "payments": rep.payments, "remittance_lines": rep.remittance_lines,
                      "deductions": rep.deductions, "deductions_pending": rep.deductions_pending,
                      "noise": rep.noise_counts, "seconds": round(time.time() - t, 1)}, indent=1))
    return 0


def cmd_reconcile(conn) -> int:
    matches = cashapp.match_all(conn, "full")
    counts = cashapp.apply(conn, matches)
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        assessed = deductions.assess_all(conn)
    written = deductions.save(conn, assessed)
    verdicts: dict[str, int] = {}
    for a in assessed:
        verdicts[a.verdict] = verdicts.get(a.verdict, 0) + 1
    print(json.dumps({"cash_application": counts, "deductions_assessed": len(assessed),
                      "assessments_written": written, "verdicts": verdicts}, indent=1))
    return 0


def cmd_evidence(conn) -> int:
    print(json.dumps(evidence.degrade(conn), indent=1, default=str))
    return 0


def cmd_restore_evidence(conn) -> int:
    """Undo evidence-1.0.0's changes to the records, verified against a rebuilt world."""
    cfg = WorldConfig()
    pq = _parquet_dir()

    def rebuild(tmp):
        load_deduction_codes(tmp)
        build_world(tmp, weekly_sales_from_parquet(pq, cfg.weeks, cfg.n_skus, cfg.seed), cfg,
                    source_note=f"M5 parquet {pq.name}")
    print(json.dumps(evidence.restore_v1(conn, database_url(), rebuild), indent=1, default=str))
    return 0


def cmd_evaluate(conn) -> int:
    report = phase2a_report(conn)
    rid = save_report(conn, report, code_version())
    ca, base, d = report["cash_application"]["full"], report["cash_application"]["exact_only_baseline"], report["deductions"]
    print(f"report {rid} on world as of {report['world']['as_of']}")
    print(f"cash application  wrong automatic postings: full {ca['false_match_rate']['k']}/{ca['auto_applied']['k']}"
          f"  baseline {base['false_match_rate']['k']}/{base['auto_applied']['k']}")
    print(f"                  dollars posted correctly without a person: full {ca['dollars_auto_applied_correctly']['share']}"
          f"  baseline {base['dollars_auto_applied_correctly']['share']}")
    sp = ca["by_noise"].get("deducted_at_payment")
    if sp:
        print(f"                  short-pays explained on the line: {sp['n']}, posted automatically and right {sp['auto_correct']},"
              f" wrong {sp['auto_wrong']}, sent to a person {sp['review']}")
    print(f"                  held for a person because another open invoice has the same amount: {ca.get('held_for_twin_amount', 0)}")
    dup = d["by_reason"].get("duplicate")
    if dup:
        print(f"deductions        duplicates in the answer key: {dup['n']}, rejected {dup['verdict_correct']},"
              f" linked to the earlier claim {dup['named_duplicate']}, needs evidence {dup['needs_evidence']}")
    for name in ("design_region", "report_region"):
        b = d[name]
        print(f"deductions {name} {'+'.join(b['regions'])}: {b['deductions']} claims, needs evidence {b['needs_evidence']['k']},"
              f" false approvals {b['false_approval']['k']}/{b['false_approval']['n']},"
              f" false disputes {b['false_dispute']['k']}/{b['false_dispute']['n']},"
              f" exact when decided {b['recoverable_exact_to_the_cent_when_decided']['k']}/{b['recoverable_exact_to_the_cent_when_decided']['n']}")
    for m in d["mistakes"]:
        print(f"  mistake: {m}")
    for row in report["recovery_simulation"]:
        print(f"recovery @ {row['reviews_per_week']}/week  engine ${row['engine']['recovered']}"
              f"  largest-first ${row['largest_amount']['recovered']}  oldest-first ${row['oldest_first']['recovered']}")
    return 0


def cmd_agent_design(conn) -> int:
    """Phase 3, design region (California) only: where the agent differs from the engine, with the truth.
    Safe to rerun while building playbooks; the scoring region is not shown."""
    from cpgos.agent import investigate as inv
    from cpgos.agent.score import score
    s = score(conn, inv.investigate(conn))
    d = s["design_region"]
    print(json.dumps({"agent": s["agent"], "design_region": d,
                      "agent_differs_from_engine": [x for x in s["agent_differs_from_engine"] if x["region"] == "CA"]},
                     indent=1, default=str))
    return 0


def cmd_agent_score(conn) -> int:
    """Phase 3, scored once on Texas and Wisconsin per agent version; the cases and reasoning are saved."""
    from psycopg.types.json import Jsonb
    from cpgos.agent import investigate as inv
    from cpgos.agent.score import score
    done = conn.execute("SELECT report_id FROM eval.report WHERE kind = 'agent' AND body->>'agent' = %s",
                        (inv.AGENT_VERSION,)).fetchone()
    if done:
        print(f"{inv.AGENT_VERSION} was already scored (report {done[0]}). A playbook change needs a new version;"
              " scoring the same version twice would let it be tuned on the scoring region.")
        return 1
    # A durable run (decision 143): killed part way, the same command resumes it without repeating a claim.
    from cpgos.agent import durable
    findings = durable.run(conn, f"agent-score:{inv.AGENT_VERSION}")["findings"]
    s = score(conn, findings)
    rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('agent', %s, %s) RETURNING report_id",
                       (code_version(), Jsonb(json.loads(json.dumps(s, default=str))))).fetchone()[0]
    _print_agent(rid, s)
    return 0


def cmd_agent_report(conn) -> int:
    """Print the latest stored agent report (scored by make agent-score) without scoring again."""
    row = conn.execute("SELECT report_id, body FROM eval.report WHERE kind = 'agent' ORDER BY report_id DESC LIMIT 1").fetchone()
    if row is None:
        print("No agent report yet: run make agent-score")
        return 1
    _print_agent(row[0], row[1])
    return 0


def _print_agent(rid, s) -> None:
    r = s["report_region"]
    print(f"report {rid}: {s['agent']} on {'+'.join(r['regions'])}, {r['claims']} claims")
    print(f"  actions {r['actions']}")
    print(f"  false disputes   agent {r['false_disputes']['k']}/{r['false_disputes']['n']}"
          f"   engine {r['engine']['false_disputes']['k']}/{r['engine']['false_disputes']['n']}")
    print(f"  false approvals  agent {r['false_approvals']['k']}/{r['false_approvals']['n']}"
          f"   engine {r['engine']['false_approvals']['k']}/{r['engine']['false_approvals']['n']}")
    print(f"  claims left undecided: engine {r['engine']['needs_evidence']}, agent requests {r['requests']['n']}"
          f" (for claims that were valid {r['requests']['claim_was_valid']}, invalid {r['requests']['claim_was_invalid']})")
    print(f"  disputes exact to the cent {r['disputes_exact_to_the_cent']['k']}/{r['disputes_exact_to_the_cent']['n']},"
          f" recoverable disputed correctly ${r['recoverable_disputed_correctly']} of ${r['true_recoverable_total']}")
    for x in s["agent_differs_from_engine"]:
        if x["region"] in r["regions"]:
            print(f"  differs: {x}")


def _distributor(conn) -> int:
    return conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]


def cmd_evidence_design(conn) -> int:
    """Evidence retrieval (decisions.md 123), California only: top-5 hit rate against the true decisive
    record for BM25-only, embedding-only, and the 0.5/0.5 hybrid. Rerunnable; the scoring region is not shown."""
    from cpgos.agent.evidence_score import CONFIGS, build_retriever, score_retrieval
    partner = _distributor(conn)
    ids = [r[0] for r in conn.execute("SELECT deduction_id FROM deduction")]
    out = {name: score_retrieval(conn, build_retriever(conn, partner, **cfg), ids)["design_region"]
          for name, cfg in CONFIGS.items()}
    print(json.dumps(out, indent=1, default=str))
    return 0


def cmd_evidence_score(conn) -> int:
    """Evidence retrieval (decisions.md 123), scored once on Texas and Wisconsin per retriever version:
    top-5 hit rate for every config, and today's agent against the same agent with its two exact-join
    heuristics swapped for a search over the evidence corpus, on the same claims."""
    from psycopg.types.json import Jsonb
    from cpgos.agent.evidence_score import CONFIGS, EVIDENCE_SCORE_VERSION, build_retriever, compare_decisions, score_retrieval
    from cpgos.agent.retrieval import RETRIEVAL_VERSION
    done = conn.execute("SELECT report_id FROM eval.report WHERE kind = 'evidence' AND body->>'version' = %s",
                        (EVIDENCE_SCORE_VERSION,)).fetchone()
    if done:
        print(f"{EVIDENCE_SCORE_VERSION} was already scored (report {done[0]}). A retriever change needs a new "
              "version; scoring the same version twice would let it be tuned on the scoring region.")
        return 1
    partner = _distributor(conn)
    ids = [r[0] for r in conn.execute("SELECT deduction_id FROM deduction")]
    retrievers = {name: build_retriever(conn, partner, **cfg) for name, cfg in CONFIGS.items()}
    retrieval_report = {name: score_retrieval(conn, r, ids) for name, r in retrievers.items()}
    design_hits = {name: (rep["design_region"]["top5_hit_rate"]["rate"] or 0) for name, rep in retrieval_report.items()}
    chosen = max(design_hits, key=lambda n: (design_hits[n], n == "bm25_only"))   # ties go to the simpler one
    decisions = compare_decisions(conn, retrievers[chosen], ids)
    body = {"version": EVIDENCE_SCORE_VERSION, "retrieval_version": RETRIEVAL_VERSION, "chosen": chosen,
           "design_region_top5_hit_rate": design_hits, "retrieval": retrieval_report, "decisions": decisions}
    rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('evidence', %s, %s) RETURNING report_id",
                       (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))).fetchone()[0]
    _print_evidence(rid, body)
    return 0


DAMAGE_SIMPLICITY = ["exact_join", "bm25", "bm25_fuzzy", "hybrid"]   # ties go to the earlier (simpler) one


def cmd_evidence_damage_design(conn) -> int:
    """Evidence retrieval on damaged claims (decisions.md 125), California only: top-5 hit rate for
    today's exact join, BM25, BM25 + character n-gram fuzzy matching, and the embedding hybrid, split
    by what is damaged (a claim's own reference, or its store). Rerunnable."""
    from cpgos.agent.evidence_damage_score import CONFIGS, damaged_claim_ids, score_retrieval
    from cpgos.agent.evidence_score import build_retriever
    partner = _distributor(conn)
    damaged = damaged_claim_ids(conn)
    retrievers = {"exact_join": None, **{name: build_retriever(conn, partner, **cfg) for name, cfg in CONFIGS.items()}}
    out = {name: score_retrieval(conn, r, damaged)["design_region"] for name, r in retrievers.items()}
    print(json.dumps({"damaged_claims": {k: sum(1 for v in damaged.values() if v == k) for k in ("store", "reference")},
                      **out}, indent=1, default=str))
    return 0


def cmd_evidence_damage_score(conn) -> int:
    """Evidence retrieval on damaged claims (decisions.md 125), scored once on Texas and Wisconsin per
    retriever version: top-5 hit rate for every method, and the agent's false disputes and false
    approvals with each, on the same damaged claims."""
    from psycopg.types.json import Jsonb
    from cpgos.agent.evidence_damage_score import CONFIGS, DAMAGE_SCORE_VERSION, compare_decisions, damaged_claim_ids, score_retrieval
    from cpgos.agent.evidence_score import build_retriever
    done = conn.execute("SELECT report_id FROM eval.report WHERE kind = 'evidence_damage' AND body->>'version' = %s",
                        (DAMAGE_SCORE_VERSION,)).fetchone()
    if done:
        print(f"{DAMAGE_SCORE_VERSION} was already scored (report {done[0]}). A method change needs a new version; "
              "scoring the same version twice would let it be tuned on the scoring region.")
        return 1
    partner = _distributor(conn)
    damaged = damaged_claim_ids(conn)
    retrievers = {"exact_join": None, **{name: build_retriever(conn, partner, **cfg) for name, cfg in CONFIGS.items()}}
    retrieval_report = {name: score_retrieval(conn, r, damaged) for name, r in retrievers.items()}
    design_hits = {name: (rep["design_region"]["reference_damaged"]["top5_hit_rate"]["rate"] or 0)
                   for name, rep in retrieval_report.items()}
    chosen = max(design_hits, key=lambda n: (design_hits[n], -DAMAGE_SIMPLICITY.index(n)))
    decisions = {name: compare_decisions(conn, r, list(damaged)) for name, r in retrievers.items()}
    body = {"version": DAMAGE_SCORE_VERSION, "chosen": chosen, "damaged_claims": len(damaged),
           "design_region_reference_hit_rate": design_hits, "retrieval": retrieval_report, "decisions": decisions}
    rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('evidence_damage', %s, %s) "
                       "RETURNING report_id", (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))).fetchone()[0]
    _print_evidence_damage(rid, body)
    return 0


def cmd_evidence_damage_report(conn) -> int:
    """Print the latest stored evidence-retrieval-on-damaged-claims report again (no scoring)."""
    row = conn.execute("SELECT report_id, body FROM eval.report WHERE kind = 'evidence_damage' "
                       "ORDER BY report_id DESC LIMIT 1").fetchone()
    if row is None:
        print("No evidence-damage report yet: run make evidence-damage-score")
        return 1
    _print_evidence_damage(row[0], row[1])
    return 0


def _print_evidence_damage(rid, body) -> None:
    print(f"report {rid}: {body['version']} chose {body['chosen']} on California (reference hit rate "
          f"{body['design_region_reference_hit_rate']})")
    r = body["retrieval"][body["chosen"]]["report_region"]
    print(f"  {body['chosen']} on {'+'.join(r['regions'])}: reference-damaged {r['reference_damaged']}")
    print(f"                        store-damaged {r['store_damaged']}")
    for name, dec in body["decisions"].items():
        r = dec["report_region"]
        print(f"  decisions ({name}): false disputes {r['false_disputes']['k']}/{r['false_disputes']['n']}"
              f"  false approvals {r['false_approvals']['k']}/{r['false_approvals']['n']}"
              f"  requests {r['requests']['n']}")


def cmd_evidence_report(conn) -> int:
    """Print the latest stored evidence-retrieval report again (no scoring)."""
    row = conn.execute("SELECT report_id, body FROM eval.report WHERE kind = 'evidence' ORDER BY report_id DESC LIMIT 1").fetchone()
    if row is None:
        print("No evidence report yet: run make evidence-score")
        return 1
    _print_evidence(row[0], row[1])
    return 0


def _print_evidence(rid, body) -> None:
    print(f"report {rid}: {body['version']} chose {body['chosen']} on California (top-5 hit rate "
          f"{body['design_region_top5_hit_rate']})")
    r = body["retrieval"][body["chosen"]]["report_region"]
    print(f"  {body['chosen']} on {'+'.join(r['regions'])}: {r['claims_with_a_decisive_record']} claims with a decisive "
          f"record, top-5 hit rate {r['top5_hit_rate']['k']}/{r['top5_hit_rate']['n']}, recall@5 {r['recall_at_5']},"
          f" mean rank {r['mean_rank_of_first_gold_record']}; {r['no_decisive_record']} claims with no decisive"
          f" record, {r['out_of_scope']} out of scope")
    for name, dec in body["decisions"].items():
        r = dec["report_region"]
        print(f"  decisions ({name}): false disputes {r['false_disputes']['k']}/{r['false_disputes']['n']}"
              f"  false approvals {r['false_approvals']['k']}/{r['false_approvals']['n']}"
              f"  requests {r['requests']['n']}")


def cmd_letters_local(conn) -> int:
    """The local model (Ollama, $0) drafts a letter for every open dispute and request case; each draft is kept
    only if every number in it traces to the case. Prints how many passed and what was invented."""
    import os
    from cpgos.agent import cases
    from cpgos.llm import LLMError, provider
    p = provider("ollama")
    try:
        p.digest()
    except LLMError as e:
        print(f"Ollama is not reachable ({e}). Start it with: ollama serve")
        return 1
    limit = int(os.environ["LIMIT"]) if os.environ.get("LIMIT") else None
    out = cases.write_letters(conn, p, limit, lambda m: print(m, flush=True))
    print(json.dumps(out, indent=1))
    return 0


def _product_codes(conn, limit: int) -> list[str]:
    return [r[0] for r in conn.execute("SELECT sku_code FROM product ORDER BY sku_id LIMIT %s", (limit,))]


def cmd_entity_design(conn) -> int:
    """Entity reconciliation (decisions.md 129), design pass only: exact, normalized, n-gram, and embedding
    against a disclosed, deterministic set of name and code variants (seed 701). Rerunnable."""
    from cpgos.entities import score as sc
    from cpgos.entities.variants import code_variant, name_variant
    names = sc.partner_candidates()
    codes = _product_codes(conn, 300)
    name_vars = sc.build_variants(sc.DESIGN_SEED, names, sc.N_PER_CANONICAL, name_variant)
    code_vars = sc.build_variants(sc.DESIGN_SEED, codes, sc.N_PER_PRODUCT, code_variant)
    out = {"name": sc.score_all(name_vars, names, "name"), "code": sc.score_all(code_vars, codes, "code")}
    print(json.dumps(out, indent=1, default=str))
    return 0


def cmd_entity_score(conn) -> int:
    """Entity reconciliation (decisions.md 129), scored once on held-out variants (seed 7001) never used
    while designing: exact, normalized, n-gram, and embedding, precision, recall, and the review-queue rate."""
    from psycopg.types.json import Jsonb
    from cpgos.entities import score as sc
    from cpgos.entities.variants import code_variant, name_variant
    done = conn.execute("SELECT report_id FROM eval.report WHERE kind = 'entities' AND body->>'version' = %s",
                        (sc.ENTITY_SCORE_VERSION,)).fetchone()
    if done:
        print(f"{sc.ENTITY_SCORE_VERSION} was already scored (report {done[0]}). A method or threshold change "
              "needs a new version; scoring the same version twice would let it be tuned on the held-out set.")
        return 1
    names = sc.partner_candidates()
    codes = _product_codes(conn, 300)
    name_vars = sc.build_variants(sc.REPORT_SEED, names, sc.N_PER_CANONICAL, name_variant)
    code_vars = sc.build_variants(sc.REPORT_SEED, codes, sc.N_PER_PRODUCT, code_variant)
    scores = {"name": sc.score_all(name_vars, names, "name"), "code": sc.score_all(code_vars, codes, "code")}
    examples = {"name": sc.example_matches("ngram", name_vars, names, "name", n_per=sc.N_PER_CANONICAL),
               "code": sc.example_matches("ngram", code_vars, codes, "code", n_per=sc.N_PER_PRODUCT)}
    body = {"version": sc.ENTITY_SCORE_VERSION, "shipped": "ngram", "scores": scores, "examples": examples}
    rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('entities', %s, %s) "
                       "RETURNING report_id", (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))
                      ).fetchone()[0]
    _print_entities(rid, body)
    return 0


def cmd_entity_report(conn) -> int:
    """Print the latest stored entity-reconciliation report (scored by make entity-score) without scoring again."""
    row = conn.execute("SELECT report_id, body FROM eval.report WHERE kind = 'entities' ORDER BY report_id DESC LIMIT 1").fetchone()
    if row is None:
        print("No entity report yet: run make entity-score")
        return 1
    _print_entities(row[0], row[1])
    return 0


def _print_entities(rid, body) -> None:
    print(f"report {rid}: {body['version']}, shipped {body['shipped']}")
    for kind, methods in body["scores"].items():
        print(f"  {kind}:")
        for meth, o in methods.items():
            print(f"    {meth}: precision {o['precision']['rate']} ({o['precision']['k']}/{o['precision']['n']})"
                  f"  recall {o['recall']['rate']} ({o['recall']['k']}/{o['recall']['n']})"
                  f"  review {o['review_rate']['rate']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["world", "reconcile", "evaluate", "evidence", "restore-evidence",
                                        "agent-design", "agent-score", "agent-report",
                                        "evidence-design", "evidence-score", "evidence-report",
                                        "evidence-damage-design", "evidence-damage-score", "evidence-damage-report",
                                        "entity-design", "entity-score", "entity-report",
                                        "letters-local"])
    args = ap.parse_args()
    with connect() as conn:
        conn.autocommit = True
        migrate(conn)
        return {"world": cmd_world, "reconcile": cmd_reconcile, "evaluate": cmd_evaluate,
                "evidence": cmd_evidence, "restore-evidence": cmd_restore_evidence,
                "agent-design": cmd_agent_design, "agent-score": cmd_agent_score,
                "agent-report": cmd_agent_report, "evidence-design": cmd_evidence_design,
                "evidence-score": cmd_evidence_score, "evidence-report": cmd_evidence_report,
                "evidence-damage-design": cmd_evidence_damage_design, "evidence-damage-score": cmd_evidence_damage_score,
                "evidence-damage-report": cmd_evidence_damage_report,
                "entity-design": cmd_entity_design, "entity-score": cmd_entity_score,
                "entity-report": cmd_entity_report,
                "letters-local": cmd_letters_local}[args.command](conn)


if __name__ == "__main__":
    sys.exit(main())
