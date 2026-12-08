"""Backward-compatible re-exports — Quant Copilot now uses xAI Grok via llm_client. """
from rag.llm_client import (  # noqa: F401
    agent_chat_completion,
    embed_query,
    embed_texts,
    generate_semantic_card,
)

# Legacy name used by older orchestrator tests
def agent_generate(**kwargs):
    raise RuntimeError(
        "agent_generate (Gemini) removed — use rag.llm_client.agent_chat_completion"
    )
