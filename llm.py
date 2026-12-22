"""Grok and Gemini model calls, plus system-prompt loading."""

from __future__ import annotations

import json
from typing import Any, TypeVar

from pydantic import BaseModel

from config import (
    GEMINI_API_KEY,
    GEMINI_FALLBACK_MODELS,
    GEMINI_MODEL,
    LLM_MODE,
    PROMPTS_DIR,
    XAI_API_KEY,
    XAI_MODEL,
    resolve_gemini_api_key,
    resolve_xai_api_key,
)

T = TypeVar("T", bound=BaseModel)

_TRACE_BUFFER: list[dict[str, Any]] = []


class LLMConfigError(RuntimeError):
    pass


def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8")


def current_mode() -> str:
    if LLM_MODE in {"gemini"}:
        return "gemini"
    return "live"


def current_provider() -> str:
    return "gemini" if current_mode() == "gemini" else "xai"


def resolved_live_key():
    return resolve_xai_api_key(XAI_API_KEY)


def resolved_gemini_key():
    resolved = resolve_gemini_api_key(GEMINI_API_KEY)
    if resolved.usable_for_gemini:
        return resolved
    return resolve_gemini_api_key()


def require_live_key() -> None:
    if current_provider() == "gemini":
        resolved = resolved_gemini_key()
        if not resolved.usable_for_gemini:
            raise LLMConfigError(resolved.error or "A usable Gemini API key is required.")
        return
    resolved = resolved_live_key()
    if resolved.provider == "gemini":
        raise LLMConfigError(
            "A Gemini key was found in XAI_API_KEY. Set GEMINI_API_KEY and LLM_MODE=gemini instead."
        )
    if not resolved.usable_for_xai:
        raise LLMConfigError(resolved.error or "A usable xAI API key is required for Grok mode.")


def _gemini_models() -> list[str]:
    models = [GEMINI_MODEL, *GEMINI_FALLBACK_MODELS]
    ordered: list[str] = []
    for name in models:
        if name and name not in ordered:
            ordered.append(name)
    return ordered


def get_chat_model(model_name: str | None = None):
    require_live_key()
    if current_provider() == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model_name or GEMINI_MODEL,
            temperature=0,
            google_api_key=resolved_gemini_key().value,
            timeout=30,
            max_retries=1,
        )
    from langchain_xai import ChatXAI

    # Assignment default: Grok via the xAI API. ChatXAI is the LangChain-compatible client.
    return ChatXAI(model=model_name or XAI_MODEL, temperature=0, api_key=resolved_live_key().value)


def _message_text(message: Any) -> str:
    if message is None:
        return ""
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(content)


def consume_traces() -> list[dict[str, Any]]:
    traces = list(_TRACE_BUFFER)
    _TRACE_BUFFER.clear()
    return traces


def _record_trace(entry: dict[str, Any]) -> None:
    _TRACE_BUFFER.append(entry)


def invoke_structured(
    schema: type[T],
    system_prompt: str,
    user_prompt: str,
    tools: list[Any] | None = None,
    stage: str = "llm",
) -> T:
    provider = current_provider()
    candidates = _gemini_models() if provider == "gemini" else [XAI_MODEL]
    last_error: Exception | None = None
    tool_events: list[dict[str, Any]] = []
    raw_result: Any = None
    model_name = candidates[0]
    base_user_prompt = user_prompt
    for candidate in candidates:
        model_name = candidate
        tool_events = []
        user_prompt = base_user_prompt
        try:
            model = get_chat_model(candidate)
            if tools:
                from langchain_core.messages import ToolMessage

                bound = model.bind_tools(tools)
                messages: list[Any] = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ]
                response = bound.invoke(messages)
                messages.append(response)
                tool_map = {tool.name: tool for tool in tools}
                for _ in range(4):
                    tool_calls = getattr(response, "tool_calls", None) or []
                    if not tool_calls:
                        break
                    for call in tool_calls:
                        tool = tool_map[call["name"]]
                        result = tool.invoke(call.get("args") or {})
                        tool_events.append({"name": call["name"], "args": call.get("args") or {}, "result": result})
                        messages.append(
                            ToolMessage(content=json.dumps(result, default=str), tool_call_id=call["id"])
                        )
                    response = bound.invoke(messages)
                    messages.append(response)
                user_prompt = (
                    user_prompt
                    + "\n\nTool evidence has been gathered. Use this evidence and return only the structured decision.\n"
                    + json.dumps(tool_events, default=str)
                )
                if getattr(response, "content", None):
                    tool_events.append({"name": "model_notes", "result": _message_text(response)[:2000]})

            structured = get_chat_model(candidate).with_structured_output(schema, include_raw=True)
            raw_result = structured.invoke(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ]
            )
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
    if last_error is not None or raw_result is None:
        raise last_error or RuntimeError("Model invocation failed")
    parsed = raw_result["parsed"] if isinstance(raw_result, dict) else raw_result
    raw_message = raw_result.get("raw") if isinstance(raw_result, dict) else None
    raw_text = _message_text(raw_message)[:4000]
    if isinstance(parsed, dict):
        parsed = schema.model_validate(parsed)
    _record_trace(
        {
            "stage": stage,
            "provider": provider,
            "model": model_name,
            "tools": tool_events,
            "raw_response": raw_text,
            "structured": parsed.model_dump(mode="json") if hasattr(parsed, "model_dump") else parsed,
        }
    )
    return parsed
