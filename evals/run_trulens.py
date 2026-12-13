"""TruLens judge runner (docs/decisions.md 135). Runs in .venv-evals, isolated (python -I), and never imports
the app: it reads items as JSON lines and appends one judged line per item, so an interrupted run resumes
where it stopped and no item is judged twice.

    .venv-evals/bin/python -I evals/run_trulens.py <litellm model> <items.jsonl> <judged.jsonl>
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

NO_STATEMENTS = "No non-trivial statements"


def main() -> int:
    model, items_path, out_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    from trulens.providers.litellm import LiteLLM
    judge = LiteLLM(model_engine=model, completion_kwargs={"api_base": "http://127.0.0.1:11434"})
    done = set()
    if out_path.exists():
        done = {json.loads(l)["id"] for l in out_path.read_text().splitlines() if l.strip()}
    items = [json.loads(l) for l in items_path.read_text().splitlines() if l.strip()]
    todo = [it for it in items if it["id"] not in done]
    print(f"{len(items)} items, {len(done)} already judged, {len(todo)} to go", flush=True)
    with out_path.open("a") as out:
        for n, it in enumerate(todo, 1):
            t = time.time()
            row = {"id": it["id"], "groundedness": None, "reasons": None, "judge_error": None}
            try:
                score, info = judge.groundedness_measure_with_cot_reasons(it["context"], it["text"])
                if isinstance(info, dict) and NO_STATEMENTS in str(info.get("reason", "")):
                    row["judge_error"] = "no non-trivial statements: nothing was judged"       # missing, not a flag
                elif score is None or score != score:
                    row["judge_error"] = "no score returned"
                else:
                    row["groundedness"] = float(score)
                row["reasons"] = [{"sentence": r.get("criteria"), "score": r.get("score")}
                                  for r in (info.get("reasons", []) if isinstance(info, dict) else [])]
                # What happened to a planted sentence is classified from these sentences by cpgos/judge.py.
            except Exception as e:                                   # a failed judge call is missing, never 0 or 1
                row["judge_error"] = f"{e.__class__.__name__}: {str(e)[:300]}"
            if it.get("relevance_prompt"):
                try:
                    rel, _ = judge.relevance_with_cot_reasons(it["relevance_prompt"], it["text"])
                    row["relevance"] = float(rel) if rel is not None and rel == rel else None
                except Exception as e:
                    row["relevance_error"] = f"{e.__class__.__name__}: {str(e)[:300]}"
            row["seconds"] = round(time.time() - t, 1)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(f"  {n}/{len(todo)} {it['id']} g={row['groundedness']} {row['seconds']}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
