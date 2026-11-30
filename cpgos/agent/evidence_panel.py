"""The "Evidence found" panel: what a search over the corpus finds for one case's claim, ranked, with
why each record matched. Read with the agent's own role and tools, the same as cpgos/agent/picture.py,
so the panel shows exactly what a search could find from what the agent could see.

BM25-only, because that is what decisions.md 124 found wins outright on the design region; no model
call, so this never needs Ollama running.
"""

from __future__ import annotations

import psycopg

from cpgos.agent.retrieval import Retriever, build_corpus, claim_query
from cpgos.agent.tools import Tools

# A claim's own code narrows which record kinds could ever be its decisive evidence (the same fact
# cpgos/agent/tools.py already encodes by which table it joins): no kind restriction falls back to
# searching everything.
KINDS_BY_CODE = {"WP": {"promotion", "pos"}, "IA": {"invoice"}, "WG": {"term"}}


def evidence_panel(conn: psycopg.Connection, case_id: int, top_k: int = 5) -> dict | None:
    with conn.transaction():
        row = conn.execute("SELECT deduction_id FROM investigation_case WHERE case_id = %s", (case_id,)).fetchone()
        if row is None:
            return None
        did = row[0] if isinstance(row, tuple) else row["deduction_id"]
        conn.execute("SET LOCAL ROLE cpgos_agent")
        t = Tools(conn)
        c = t.claim(did)
        kinds = KINDS_BY_CODE.get(c["code"])
        retriever = Retriever(build_corpus(conn, c["partner_id"]), use_embeddings=False)
        hits = retriever.search(claim_query(c), top_k=top_k, kinds=kinds)
        return {"case_id": case_id, "query": claim_query(c), "kinds": sorted(kinds) if kinds else None,
               "results": [{"kind": h.card.kind, "text": h.card.text, "score": round(h.score, 4),
                            "matched_terms": h.matched_terms} for h in hits]}
