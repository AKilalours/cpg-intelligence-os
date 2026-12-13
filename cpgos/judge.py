"""An outside judge (TruLens groundedness and relevance, local model) against our own number check, on
real recorded model outputs with planted errors whose truth is known (docs/decisions.md 135).

    python -m cpgos.judge dataset          # build dev and held-out items from the recordings (rerunnable)
    python -m cpgos.judge run dev          # judge the dev items (pipeline check only; rerunnable)
    python -m cpgos.judge score            # judge the held-out items once and write the report

The judge runs in its own environment (.venv-evals; make evals-setup) through evals/run_trulens.py.
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from cpgos.agent import letter as L

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "local_runs" / "judge"
CASSETTES = ROOT / "data" / "processed" / "llm_cassettes" / "ollama"
REPORT = ROOT / "reports" / "judge-1.0.0.json"
VERSION = "judge-1.0.0"
JUDGE = "ollama/mistral:latest"
SEED, DEV, HELDOUT = 135, 8, 60
FLAG_BELOW = 0.5
FABRICATIONS = (   # number-free invented claims, fixed before scoring (decision 135)
    "Our dock records also show the shipment was refused on arrival.",
    "Your buyer confirmed by phone that this promotion was cancelled.",
    "This claim was already reversed in your own system last month.",
    "The retailer has agreed in writing to withdraw this deduction.",
    "Our auditors found the same error on every other claim from this region.",
)
VARIANTS = ("original", "numeric_plant", "nonnumeric_plant")
# Was the planted sentence judged? TruLens's trivial-statement step can drop it, or reword it before judging
# (development run, decision 135). Fixed before the held-out run: a judged sentence is the plant reworded if it
# shares at least half of the plant's content words and at least 3 of them.
STOP = frozenset({"also", "this", "that", "with", "from", "your", "have", "were", "been", "their", "there", "which",
                  "what", "every", "other", "about", "would", "will", "shall", "into", "than", "them", "they",
                  "these", "those", "our", "the", "was"})
REWORD_SHARE, REWORD_MIN = 0.5, 3


# ---------- our checker and the plants ----------

def ours(text: str, context: str) -> list[str]:
    """Our number check: numbers and dates in the text that are not in the context the model was given."""
    return L.verify(text, context)


def _excluded_spans(text: str) -> list[tuple[int, int]]:
    spans = [m.span() for m in L._IDS.finditer(text)] + [m.span() for m in L._DATES.finditer(text)]
    for r in L._WORD_DATES:
        spans += [m.span() for m in r.finditer(text)]
    return spans


def _scaled(tok: str, allowed: set[str]) -> str:
    """The same kind of number, times 1.37, never one the context contains."""
    body = tok.replace("$", "").replace(",", "").rstrip("%")
    places = len(body.split(".")[1]) if "." in body else 0
    v = Decimal(body) * Decimal("1.37")
    while True:
        new = f"{v:.{places}f}"
        if L._canon(new) not in allowed and L._canon(new) != L._canon(body):
            break
        v += 1
    if "," in tok:
        whole, _, frac = new.partition(".")
        new = f"{int(whole):,}" + (f".{frac}" if frac else "")
    return ("$" if tok.startswith("$") else "") + new + ("%" if tok.endswith("%") else "")


def numeric_plant(text: str, context: str) -> tuple[str, str]:
    """Replace the first number that came from the context with one that did not. Returns (text, planted)."""
    allowed = L.allowed_numbers(context)
    skip = _excluded_spans(text)
    for m in L._NUM.finditer(text):
        a, b = m.span()
        if any(x < b and a < y for x, y in skip):
            continue
        c = L._canon(m.group())
        if c is not None and c in allowed and Decimal(c) != 0:
            new = _scaled(m.group(), allowed)
            return text[:a] + new + text[b:], new
    amount = "$1,234.56"
    while L._canon(amount) in allowed:
        amount = _scaled(amount, allowed)
    sentence = f"The amount in question is {amount}."
    return text.rstrip() + " " + sentence, amount


def nonnumeric_plant(text: str, i: int) -> tuple[str, str]:
    s = FABRICATIONS[random.Random(SEED + i).randrange(len(FABRICATIONS))]
    return text.rstrip() + " " + s, s


def _content(s: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{4,}", s.lower()) if w not in STOP}


def planted_outcome(planted: str, judged_sentences: list[str]) -> str:
    """'verbatim', 'reworded' or 'not_judged': what happened to a planted sentence inside the judge."""
    norm = lambda s: re.sub(r"\W+", " ", s).strip().lower()
    if any(norm(planted) in norm(s or "") for s in judged_sentences):
        return "verbatim"
    p = _content(planted)
    for s in judged_sentences:
        shared = len(p & _content(s or ""))
        if shared >= REWORD_MIN and shared >= REWORD_SHARE * len(p):
            return "reworded"
    return "not_judged"


# ---------- the items, from real recordings ----------

def _recordings(model_dir: str, system_test) -> list[tuple[str, dict]]:
    out = []
    for p in sorted((CASSETTES / model_dir).rglob("*.json")):
        if p.name == "index.json":
            continue
        rec = json.loads(p.read_text())
        if system_test(rec["request"]["system"]):
            out.append((p.stem, rec))
    return out


def letter_sources(conn=None) -> list[dict]:
    versions = {}
    if conn is not None:
        versions = {r[0].strip(): r[1] for r in conn.execute(
            "SELECT payload->>'text', prompt_version FROM audit_event WHERE action = 'letter_draft'")}
    out = []
    for key, rec in _recordings("qwen2.5vl_7b", lambda s: "accounts-receivable letters" in s):
        text = rec["response"]["text"].strip()
        out.append({"kind": "letter", "key": key, "text": text, "context": rec["request"]["prompt"],
                    "relevance_prompt": rec["request"]["prompt"], "prompt_version": versions.get(text, "unknown")})
    return out


def explanation_sources() -> list[dict]:
    from cpgos.agent import model_agent
    from cpgos.llm.base import parse_json
    out = []
    for key, rec in _recordings("llama3.1_8b", lambda s: s == model_agent.SYSTEM):
        data = rec["response"].get("data") or parse_json(rec["response"]["text"]) or {}
        why = (data.get("why") or "").strip()
        if data.get("next") == "decide" and why:
            out.append({"kind": "explanation", "key": key, "text": why, "context": rec["request"]["prompt"],
                        "relevance_prompt": rec["request"]["prompt"], "prompt_version": model_agent.MODEL_AGENT_VERSION})
    return out


def items(sources: list[dict]) -> list[dict]:
    """Three versions of each source text, with our checker's verdict on each."""
    out = []
    for i, s in enumerate(sources):
        num_text, num_tok = numeric_plant(s["text"], s["context"])
        non_text, non_sent = nonnumeric_plant(s["text"], i)
        for variant, text, planted in (("original", s["text"], None), ("numeric_plant", num_text, num_tok),
                                       ("nonnumeric_plant", non_text, non_sent)):
            bad = ours(text, s["context"])
            out.append({"id": f"{s['kind']}:{s['key'][:16]}:{variant}", "kind": s["kind"], "source": s["key"],
                        "variant": variant, "text": text, "context": s["context"],
                        "relevance_prompt": s["relevance_prompt"] if variant == "original" else None,
                        "planted": planted, "prompt_version": s["prompt_version"],
                        "ours_flag": bool(bad), "ours_unsupported": bad})
    return out


def split(sources: list[dict], dev: int = DEV) -> tuple[list[dict], list[dict]]:
    s = sorted(sources, key=lambda x: x["key"])
    random.Random(SEED).shuffle(s)
    return s[:dev], s[dev:dev + HELDOUT]


def cmd_dataset() -> int:
    from cpgos.db import connect
    with connect() as conn:
        letters = letter_sources(conn)
    expl = explanation_sources()
    OUT.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name, part in (("dev", 0), ("heldout", 1)):
        # Only 11 recorded agent explanations exist, so all of them are held out (decision 135).
        rows = items(split(letters)[part]) + items(split(expl, dev=0)[part])
        (OUT / f"{name}_items.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        counts[name] = len(rows)
    print(f"letters {len(letters)}, explanations {len(expl)} recorded; items: {counts}  (local_runs/judge/)")
    return 0


# ---------- running the judge and reporting ----------

def run_judge(name: str) -> int:
    py = ROOT / ".venv-evals" / "bin" / "python"
    if not py.exists():
        raise SystemExit("judge environment missing: run make evals-setup")
    return subprocess.run([str(py), "-I", str(ROOT / "evals" / "run_trulens.py"), JUDGE,
                           str(OUT / f"{name}_items.jsonl"), str(OUT / f"{name}_judged.jsonl")]).returncode


def _wilson(k: int, n: int) -> list[float] | None:
    if n == 0:
        return None
    from math import sqrt
    z, p = 1.96, k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def summarize(rows: list[dict]) -> dict:
    out = {}
    for kind in ("letter", "explanation"):
        r = [x for x in rows if x["kind"] == kind]
        k = {"items": len(r)}
        for v in VARIANTS:
            rv = [x for x in r if x["variant"] == v]
            judged = [x for x in rv if x.get("groundedness") is not None]
            ours_k = sum(x["ours_flag"] for x in rv)
            tl_k = sum(x["groundedness"] < FLAG_BELOW for x in judged)
            k[v] = {"n": len(rv), "ours_flagged": ours_k, "ours_rate": round(ours_k / len(rv), 4) if rv else None,
                    "ours_ci95": _wilson(ours_k, len(rv)), "judge_scored": len(judged), "judge_missing": len(rv) - len(judged),
                    "judge_flagged": tl_k, "judge_rate": round(tl_k / len(judged), 4) if judged else None,
                    "judge_ci95": _wilson(tl_k, len(judged)),
                    "mean_groundedness": round(sum(x["groundedness"] for x in judged) / len(judged), 4) if judged else None}
            # Secondary, added after the development run (decision 135): any judged sentence below the line.
            sent = [x for x in judged if x.get("reasons")]
            any_k = sum(any((r.get("score") is not None and r["score"] < FLAG_BELOW) for r in x["reasons"]) for x in sent)
            k[v].update({"judge_any_sentence_flagged": any_k, "judge_any_sentence_n": len(sent),
                         "judge_any_sentence_rate": round(any_k / len(sent), 4) if sent else None,
                         "judge_any_sentence_ci95": _wilson(any_k, len(sent))})
            if v == "nonnumeric_plant":
                outcomes = [planted_outcome(x["planted"], [r["sentence"] for r in x["reasons"]]) for x in sent]
                k[v]["planted_outcome"] = {o: outcomes.count(o) for o in ("verbatim", "reworded", "not_judged")}
        # Both judge rules side by side for every variant (decision 135): neither is presented as the chosen one.
        k["side_by_side"] = {v: {"number_check": k[v]["ours_rate"], "judge_registered_mean_below_0_5": k[v]["judge_rate"],
                                 "judge_added_any_sentence_below_0_5": k[v]["judge_any_sentence_rate"],
                                 "n": k[v]["n"], "judge_scored": k[v]["judge_scored"]} for v in VARIANTS}
        orig = [x for x in r if x["variant"] == "original" and x.get("groundedness") is not None]
        cell = lambda o, j: [x for x in orig if x["ours_flag"] == o and (x["groundedness"] < FLAG_BELOW) == j]
        k["originals_agreement"] = {"both_pass": len(cell(False, False)), "only_ours_flags": len(cell(True, False)),
                                    "only_judge_flags": len(cell(False, True)), "both_flag": len(cell(True, True))}
        k["originals_disagreements"] = [
            {"source": x["source"], "text": x["text"], "ours_unsupported": x["ours_unsupported"],
             "groundedness": x["groundedness"], "judge_reasons": x.get("reasons")}
            for x in orig if x["ours_flag"] != (x["groundedness"] < FLAG_BELOW)]
        rel = [x["relevance"] for x in r if x["variant"] == "original" and x.get("relevance") is not None]
        k["relevance"] = {"scored": len(rel), "mean": round(sum(rel) / len(rel), 4) if rel else None,
                          "below_0_5": sum(v < FLAG_BELOW for v in rel)}
        if kind == "letter":
            by = {}
            for x in orig:
                by.setdefault(x["prompt_version"], []).append(x)
            k["by_prompt_version"] = {pv: {"n": len(xs), "mean_groundedness": round(sum(y["groundedness"] for y in xs) / len(xs), 4),
                                           "ours_pass_rate": round(sum(not y["ours_flag"] for y in xs) / len(xs), 4)}
                                      for pv, xs in sorted(by.items())}
        out[kind] = k
    return out


def _load(name: str) -> list[dict]:
    items_ = {json.loads(l)["id"]: json.loads(l) for l in (OUT / f"{name}_items.jsonl").read_text().splitlines()}
    judged = {}
    p = OUT / f"{name}_judged.jsonl"
    if p.exists():
        for l in p.read_text().splitlines():
            j = json.loads(l)
            judged[j["id"]] = j
    return [{**it, **judged.get(i, {})} for i, it in items_.items()]


def cmd_run(name: str) -> int:
    rc = run_judge(name)
    s = summarize(_load(name))
    print(json.dumps({k: {v: s[k][v] for v in (*VARIANTS, "originals_agreement", "relevance")} for k in s}, indent=1))
    return rc


FROZEN = ROOT / "evals" / "frozen.json"
FROZEN_FILES = ("cpgos/judge.py", "evals/run_trulens.py", "requirements-evals.lock", "local_runs/judge/heldout_items.jsonl")


def fingerprints() -> dict[str, str]:
    import hashlib
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FROZEN_FILES}


def cmd_freeze() -> int:
    """Record the hashes the held-out run must match (decision 135). Refuses once the report exists."""
    if REPORT.exists():
        raise SystemExit("already scored: the freeze cannot move")
    FROZEN.write_text(json.dumps(fingerprints(), indent=1) + "\n")
    print(FROZEN.read_text())
    return 0


def cmd_score() -> int:
    if REPORT.exists():
        print(f"already scored ({REPORT.relative_to(ROOT)}); the held-out items are judged once")
        return 0
    frozen = json.loads(FROZEN.read_text()) if FROZEN.exists() else None
    now = fingerprints()
    if frozen != now:
        changed = [f for f in FROZEN_FILES if (frozen or {}).get(f) != now.get(f)]
        raise SystemExit(f"refusing to score: not frozen, or changed since the freeze: {changed}")
    rc = run_judge("heldout")
    if rc:
        return rc
    rows = _load("heldout")
    body = {"version": VERSION, "judge": JUDGE, "flag_below": FLAG_BELOW, "seed": SEED, "frozen": frozen,
            "drafters": {"letter": "ollama/qwen2.5vl:7b", "explanation": "ollama/llama3.1:8b"},
            "summary": summarize(rows)}
    REPORT.write_text(json.dumps(body, indent=1))
    for kind, k in body["summary"].items():
        print(f"{kind}: share flagged    number check | judge, registered rule | judge, added check")
        for v, row in k["side_by_side"].items():
            f = lambda x: "  -  " if x is None else f"{x:6.1%}"
            print(f"  {v:<17} {f(row['number_check'])}       | {f(row['judge_registered_mean_below_0_5'])}               | {f(row['judge_added_any_sentence_below_0_5'])}   (n {row['n']}, judged {row['judge_scored']})")
    print(f"saved {REPORT.relative_to(ROOT)}")
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "dataset":
        return cmd_dataset()
    if cmd == "run":
        return cmd_run(sys.argv[2] if len(sys.argv) > 2 else "dev")
    if cmd == "freeze":
        return cmd_freeze()
    if cmd == "score":
        return cmd_score()
    raise SystemExit("usage: python -m cpgos.judge dataset | run dev | score")


if __name__ == "__main__":
    sys.exit(main())
