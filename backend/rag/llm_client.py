"""xAI Grok client (OpenAI-compatible). Cursor chat does NOT expose this key."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from config.storage_config import get_storage_settings

log = logging.getLogger("clsa.rag")

XAI_BASE_URL = "https://api.x.ai/v1"

_SUMMARY_PROMPT = """You are a quantitative derivatives librarian indexing production code.
Return STRICT JSON with keys:
  semantic_summary (string): bilingual Chinese + English explanation of the algorithm/math,
  latex_formulas (string): exact formulas in $...$ / $$...$$ when present, else empty string,
  io_definitions (string): input parameters and output variables with units/conventions.
No markdown fences. Code context follows.
"""


def _client():
    settings = get_storage_settings()
    key = (settings.XAI_API_KEY or "").strip()
    if not key:
        raise RuntimeError("XAI_API_KEY is not configured")
    from openai import OpenAI

    return OpenAI(api_key=key, base_url=settings.XAI_BASE_URL or XAI_BASE_URL)


def generate_semantic_card(
    *,
    symbol_name: str,
    source_path: str,
    raw_code: str,
    docstring: str = "",
) -> dict[str, str]:
    """Call INDEXER_MODEL_NAME to build a financial semantic card."""
    settings = get_storage_settings()
    client = _client()
    payload = (
        f"symbol: {symbol_name}\npath: {source_path}\n"
        f"docstring:\n{docstring[:1500]}\n\ncode:\n{raw_code[:8000]}"
    )
    resp = client.chat.completions.create(
        model=settings.INDEXER_MODEL_NAME,
        messages=[
            {"role": "system", "content": _SUMMARY_PROMPT},
            {"role": "user", "content": payload},
        ],
        temperature=0.2,
    )
    text = (resp.choices[0].message.content or "") if resp.choices else ""
    return _parse_card_json(text, symbol_name=symbol_name)


_local_embedder = None


def _local_model_name(settings) -> str:
    name = (settings.EMBEDDING_MODEL_NAME or "").strip()
    if name.startswith("local:"):
        return name.split(":", 1)[1] or "sentence-transformers/all-mpnet-base-v2"
    # Default local when xAI embeddings unavailable for this team
    return "sentence-transformers/all-mpnet-base-v2"


def _embed_local(texts: List[str], *, as_query: bool = False) -> List[List[float]]:
    global _local_embedder
    settings = get_storage_settings()
    if _local_embedder is None:
        from sentence_transformers import SentenceTransformer

        _local_embedder = SentenceTransformer(_local_model_name(settings))
        log.info("loaded local embedder %s", _local_model_name(settings))
    prefix = "query: " if as_query else "passage: "
    chunk = [prefix + (t or "") for t in texts]
    vecs = _local_embedder.encode(chunk, normalize_embeddings=True)
    dim = int(settings.EMBEDDING_DIMS or 768)
    out: List[List[float]] = []
    for v in vecs:
        arr = [float(x) for x in v]
        if len(arr) > dim:
            arr = arr[:dim]
        elif len(arr) < dim:
            arr = arr + [0.0] * (dim - len(arr))
        out.append(arr)
    return out


def _embed_xai(texts: List[str], *, as_query: bool = False) -> List[List[float]]:
    settings = get_storage_settings()
    client = _client()
    dim = int(settings.EMBEDDING_DIMS or 768)
    prefix = "query: " if as_query else "passage: "
    out: List[List[float]] = []
    batch = 16
    model = settings.EMBEDDING_MODEL_NAME
    if model.startswith("local:"):
        raise RuntimeError("local embedding model selected")
    for i in range(0, len(texts), batch):
        chunk = [prefix + (t or "") for t in texts[i : i + batch]]
        resp = client.embeddings.create(
            model=model,
            input=chunk,
            dimensions=dim,
            encoding_format="float",
        )
        data = sorted(list(resp.data or []), key=lambda d: getattr(d, "index", 0))
        if len(data) != len(chunk):
            raise RuntimeError("embedding count mismatch")
        for item in data:
            vec = [float(x) for x in item.embedding]
            if len(vec) > dim:
                vec = vec[:dim]
            elif len(vec) < dim:
                vec = vec + [0.0] * (dim - len(vec))
            out.append(vec)
    return out


def embed_texts(texts: List[str], *, as_query: bool = False) -> List[List[float]]:
    """Embed texts: prefer xAI when model is not local:*; else sentence-transformers."""
    settings = get_storage_settings()
    name = (settings.EMBEDDING_MODEL_NAME or "").strip()
    if name.startswith("local:") or name == "":
        return _embed_local(texts, as_query=as_query)
    try:
        return _embed_xai(texts, as_query=as_query)
    except Exception as e:
        log.warning("xAI embeddings unavailable (%s); falling back to local ST", e)
        return _embed_local(texts, as_query=as_query)


def embed_query(text: str) -> List[float]:
    return embed_texts([text], as_query=True)[0]


def _parse_card_json(text: str, *, symbol_name: str) -> dict[str, str]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return {
                "semantic_summary": text[:2000] or f"Code symbol {symbol_name}",
                "latex_formulas": "",
                "io_definitions": "",
            }
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return {
                "semantic_summary": text[:2000],
                "latex_formulas": "",
                "io_definitions": "",
            }
    summary = str(data.get("semantic_summary") or "").strip()
    latex = str(data.get("latex_formulas") or "").strip()
    io_def = str(data.get("io_definitions") or "").strip()
    if io_def:
        summary = f"{summary}\n\nIO:\n{io_def}".strip()
    return {
        "semantic_summary": summary or f"Code symbol {symbol_name}",
        "latex_formulas": latex,
        "io_definitions": io_def,
    }


def openai_tools_from_declarations(decls: List[dict]) -> List[dict]:
    """Convert our TOOL_DECLARATIONS into OpenAI tools schema."""
    tools = []
    for d in decls:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": d["name"],
                    "description": d.get("description") or "",
                    "parameters": d.get("parameters") or {"type": "object", "properties": {}},
                },
            }
        )
    return tools


def agent_chat_completion(
    *,
    system: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[dict]] = None,
) -> Any:
    """One OpenAI-compatible chat.completions call (Grok)."""
    settings = get_storage_settings()
    client = _client()
    payload: Dict[str, Any] = {
        "model": settings.AGENT_MODEL_NAME,
        "messages": [{"role": "system", "content": system}, *messages],
        "temperature": 0.2,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    return client.chat.completions.create(**payload)
