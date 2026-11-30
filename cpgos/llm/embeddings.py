"""Local text embeddings via Ollama, cached on disk by (model, text): $0, record/replay like the LLM cassettes.

Why a cache: the retrieval corpus (cpgos/agent/retrieval.py) embeds the same few thousand cards every time it is
built, and CI has no Ollama running. A vector cached by model and exact text behaves like a cassette
(cpgos/llm/base.py): record once wherever Ollama is running, replay everywhere else, with no drift because a
model was re-pulled (the model name is part of the key; embedding models rarely redigest in place, so unlike
base.py this does not also key on a build digest).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx

from cpgos import config

CACHE_ROOT = Path(__file__).resolve().parents[2] / "data" / "processed" / "llm_cassettes" / "ollama_embeddings"
DEFAULT_MODEL = "nomic-embed-text"
DEFAULT_URL = "http://127.0.0.1:11434"


class EmbeddingError(RuntimeError):
    pass


def _key(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\n{text}".encode()).hexdigest()


def _path(root: Path, key: str) -> Path:
    return root / key[:2] / f"{key}.json"


def embed_many(texts: list[str], model: str | None = None, url: str | None = None, mode: str | None = None,
               root: Path | None = None, timeout: float = 60.0) -> list[list[float]]:
    """One embedding vector per text, in the given order.

    mode follows CPGOS_LLM_MODE: "auto" (default) calls Ollama only for texts not already cached, and records
    the result; "replay" never calls Ollama, and a cache miss is an error (CI's mode); "record" always calls
    and overwrites the cached vector.
    """
    model = model or config.get("CPGOS_OLLAMA_EMBED_MODEL", DEFAULT_MODEL)
    url = (url or config.get("CPGOS_OLLAMA_URL", DEFAULT_URL)).rstrip("/")
    mode = mode or config.get("CPGOS_LLM_MODE", "auto")
    if mode not in ("auto", "replay", "record"):
        raise ValueError(f"CPGOS_LLM_MODE must be auto, replay, or record, not {mode!r}")
    root = root or CACHE_ROOT
    out: list[list[float] | None] = [None] * len(texts)
    todo = list(range(len(texts))) if mode == "record" else [
        i for i, t in enumerate(texts) if not _path(root, _key(model, t)).is_file()]
    for i, t in enumerate(texts):
        if i not in todo:
            out[i] = json.loads(_path(root, _key(model, t)).read_text())["embedding"]
    if todo and mode == "replay":
        raise EmbeddingError(f"no cached embedding for {len(todo)} of {len(texts)} text(s) under model {model!r}; "
                             "run once with Ollama running (CPGOS_LLM_MODE=auto or =record) to record them")
    for i in todo:
        vec = _call(texts[i], model, url, timeout)
        out[i] = vec
        p = _path(root, _key(model, texts[i]))
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"model": model, "text": texts[i], "embedding": vec}))
        tmp.replace(p)
    return out  # type: ignore[return-value]


def _call(text: str, model: str, url: str, timeout: float) -> list[float]:
    try:
        r = httpx.post(f"{url}/api/embed", json={"model": model, "input": text}, timeout=timeout)
    except httpx.HTTPError as e:
        raise EmbeddingError(f"Ollama is not reachable at {url} ({e.__class__.__name__}). Start it: ollama serve") from e
    if r.status_code != 200:
        raise EmbeddingError(f"Ollama returned {r.status_code}: {r.text[:300]}")
    body = r.json()
    vecs = body.get("embeddings")
    if not vecs:
        raise EmbeddingError(f"Ollama /api/embed returned no embeddings for model {model!r}: {body}")
    return vecs[0]
