"""The "Evidence found" panel: what a search over the corpus finds for one case's claim, ranked, with
why each record matched. Read with the agent's own role and tools, the same as cpgos/agent/picture.py,
so the panel shows exactly what a search could find from what the agent could see -- the claim's own
reference, never the true one under any damage (the agent is never shown that either, docs/decisions.md
125, and this panel must not become a side door to it).

BM25 + character n-gram fuzzy matching on the reference, because that is what decisions.md 125 found
wins outright on the design region once a reference can be damaged. No model call, so this never needs
Ollama running.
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
        ref = c.get("raw_invoice_ref")
        retriever = Retriever(build_corpus(conn, c["partner_id"]), use_embeddings=False, fuzzy_ref=True, beta=0.5)
        hits = retriever.search(claim_query(c), top_k=top_k, kinds=kinds, query_ref=ref)
        out = {"case_id": case_id, "query": claim_query(c), "kinds": sorted(kinds) if kinds else None,
              "results": [{"kind": h.card.kind, "text": h.card.text, "score": round(h.score, 4),
                           "matched_terms": h.matched_terms} for h in hits]}
        # Not "was this damaged" (the agent is never told that, or what the true reference was) -- only
        # whether the reference as written on the claim is the exact text of the best match on file, the
        # same comparison a reviewer could make by eye from what is already shown above.
        top_ref = hits[0].card.meta.get("ref") if hits and hits[0].card.kind == "invoice" else None
        if ref and top_ref:
            out["reference"] = {"on_claim": ref, "closest_on_file": top_ref, "confidence": round(hits[0].score, 4),
                                "exact_match": ref.strip().upper() == top_ref.strip().upper()}
        return out
