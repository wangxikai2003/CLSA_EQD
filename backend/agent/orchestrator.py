"""Grok (xAI) tool-calling orchestrator emitting SSE JSON frames."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Generator, List, Optional

from agent.tools import TOOL_DECLARATIONS, dispatch_tool, set_ui_context
from config.storage_config import get_storage_settings

log = logging.getLogger("clsa.agent")

SYSTEM_PROMPT = """You are the CLSA EQD Quant Copilot — an institutional desk assistant for
volatility, exotic pricing, QIS strategies, correlation, and event-driven research.

Rules:
1. Reply in the user's language (Chinese or English) with desk-level quantitative precision.
2. Format all mathematics in clean LaTeX using $...$ or $$...$$.
3. Ground every algorithmic/formula explanation in retrieved backend code via
   search_algorithm_knowledge; cite exact file paths and symbol names.
4. Ground every backtest/drawdown interpretation in numbers from
   analyze_qis_backtest_attribution and/or query_market_and_vol_context — never invent figures.
5. Use inspect_ui_context_snapshot when the question refers to "current", "this chart", or on-screen KPIs.
   Trust kpiSummary numbers when present (e.g. background_vol, implied_earning_move, final_nav_multiple).
6. Prefer concise, structured answers; lead with the conclusion, then formulas and citations.
7. Tool budget is **per user question** (each /chat request), not per chat session:
   at most a few search/tool rounds, then answer. Batch lookups; do not loop tools.
8. UI context pitfalls:
   - Event Driven `status_filter=INVERTED` is a **table filter** (OK inverted strips via
     is_inverted_ok_status), NOT a claim that near-term IV < far-term IV. Use selected_wls_status
     and kpiSummary for the focused event.
   - Fields like structureMode / volMode / spot belong to Booster/Exotic — if module_tag is qis
     or event_driven, ignore those and use strategy_id / signal_mode / selected strip KPIs.
   - This app has **no exchange margin / SPAN / Reg-T engine**. If asked about 保证金 and
     margin_model is none_in_repo (or search finds nothing), say so clearly — do not invent.
9. QIS signal formulas live in backend/engine/calendar_vol_strategy.py (and related engines).
   Search those paths when the user asks how the current strategy signal is computed.
"""

# Per user question (/chat request): tool-calling rounds before forcing a final answer.
# Resets on every new question — not a whole-session budget.
MAX_TOOL_ROUNDS = 6


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _message_dict(msg) -> Dict[str, Any]:
    """Normalize OpenAI ChatCompletion message → dict for next turn."""
    out: Dict[str, Any] = {
        "role": getattr(msg, "role", None) or "assistant",
        "content": getattr(msg, "content", None),
    }
    tool_calls = getattr(msg, "tool_calls", None)
    if tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments or "{}",
                },
            }
            for tc in tool_calls
        ]
    return out


def _extract_tool_calls(msg) -> List[dict]:
    out: List[dict] = []
    for tc in getattr(msg, "tool_calls", None) or []:
        raw_args = tc.function.arguments or "{}"
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            args = {}
        out.append({"id": tc.id, "name": tc.function.name, "args": args})
    return out


def run_chat_sse(
    messages: List[Dict[str, Any]],
    ui_context: Optional[Dict[str, Any]] = None,
    *,
    generate_fn=None,
) -> Generator[str, None, None]:
    """Yield SSE frames for one agent turn."""
    settings = get_storage_settings()
    set_ui_context(ui_context or {})

    if not settings.grok_ready and generate_fn is None:
        yield _sse({"type": "status", "content": "xAI Grok API key 未配置（XAI_API_KEY）"})
        yield _sse(
            {
                "type": "token",
                "content": (
                    "Quant Copilot 尚未就绪：Cursor 聊天用的 Grok **不会**把 API Key 交给应用。"
                    "请到 https://console.x.ai 创建 `XAI_API_KEY`，写入 Secret Manager "
                    "`clsa-eqd-xai-api-key` 或本地 `.env`，然后重试。"
                ),
            }
        )
        yield _sse({"type": "done"})
        return

    yield _sse(
        {
            "type": "status",
            "content": f"本问工具预算 {MAX_TOOL_ROUNDS} 轮 · preparing tools for this question…",
        }
    )

    working: List[Dict[str, Any]] = []
    for m in messages:
        role = m.get("role") or "user"
        text = m.get("content") or m.get("text") or ""
        if role == "model":
            role = "assistant"
        working.append({"role": role, "content": str(text)})

    if working and ui_context:
        blob = json.dumps(ui_context, ensure_ascii=False, default=str)[:2800]
        last = working[-1]
        last["content"] = f"{last.get('content') or ''}\n\n[UI_CONTEXT]\n{blob}"

    try:
        from rag.llm_client import agent_chat_completion, openai_tools_from_declarations

        tools = openai_tools_from_declarations(TOOL_DECLARATIONS)

        def _default_gen(**kw):
            return agent_chat_completion(
                system=SYSTEM_PROMPT,
                messages=kw["messages"],
                tools=kw.get("tools"),
            )

        gen = generate_fn or _default_gen

        citations: List[dict] = []

        def _stream_answer(text: str) -> Generator[str, None, None]:
            if citations:
                yield _sse({"type": "citation", "sources": citations})
            body = (text or "").strip()
            if not body:
                body = (
                    "已检索到相关代码片段，但模型未生成完整答复。"
                    "请把问题拆成更具体的一点（例如只问 WLS strip，或只问 term structure）再试。"
                )
            step = max(24, len(body) // 40 or 24)
            for i in range(0, len(body), step):
                yield _sse({"type": "token", "content": body[i : i + step]})
            yield _sse({"type": "done"})

        def _parse_gen(resp) -> tuple[Any, List[dict], str]:
            if hasattr(resp, "choices"):
                msg = resp.choices[0].message
                return msg, _extract_tool_calls(msg), msg.content or ""
            if isinstance(resp, dict):
                return None, resp.get("tool_calls") or [], resp.get("content") or ""
            return None, [], getattr(resp, "text", None) or str(resp)

        for round_i in range(MAX_TOOL_ROUNDS):
            resp = gen(messages=working, tools=tools)
            msg, calls, text = _parse_gen(resp)

            if not calls:
                yield from _stream_answer(text)
                return

            if msg is not None:
                working.append(_message_dict(msg))
            else:
                working.append(
                    {
                        "role": "assistant",
                        "content": text or None,
                        "tool_calls": [
                            {
                                "id": c.get("id") or f"call_{i}",
                                "type": "function",
                                "function": {
                                    "name": c["name"],
                                    "arguments": json.dumps(c.get("args") or {}),
                                },
                            }
                            for i, c in enumerate(calls)
                        ],
                    }
                )

            for call in calls:
                name = call["name"]
                args = call.get("args") or {}
                yield _sse(
                    {
                        "type": "status",
                        "content": f"本问工具 {round_i + 1}/{MAX_TOOL_ROUNDS}: {name}…",
                    }
                )
                result = dispatch_tool(name, args)
                if name == "search_algorithm_knowledge":
                    for h in result.get("hits") or []:
                        citations.append(
                            {
                                "path": h.get("path"),
                                "symbol": h.get("symbol"),
                                "module": h.get("module"),
                            }
                        )
                working.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or "call_0",
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )

        # This question's tool budget exhausted — answer from gathered tool results.
        yield _sse(
            {
                "type": "status",
                "content": "本问检索轮次已用尽，正在作答 · answering from retrieved context…",
            }
        )
        working.append(
            {
                "role": "user",
                "content": (
                    "Stop calling tools for this question. Using only the tool results "
                    "already gathered for this turn, write the full quantitative answer "
                    "now with LaTeX and citations."
                ),
            }
        )
        final = gen(messages=working, tools=None)
        _, _, final_text = _parse_gen(final)
        yield from _stream_answer(final_text)
    except Exception as e:
        log.exception("agent chat failed")
        yield _sse({"type": "status", "content": f"错误: {e}"})
        yield _sse({"type": "token", "content": f"Quant Copilot 失败：{e}"})
        yield _sse({"type": "done"})
