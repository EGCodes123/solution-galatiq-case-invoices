"""Runtime settings, paths, and API-key configuration."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

INVENTORY_DB = Path(os.getenv("INVENTORY_DB", ROOT / "inventory.db"))
PAYMENTS_DB = Path(os.getenv("PAYMENTS_DB", ROOT / "payments.db"))
PROMPTS_DIR = ROOT / "system_prompts"
DEFAULT_AS_OF = date.fromisoformat(os.getenv("AS_OF_DATE", "2026-02-01"))
LLM_MODE = os.getenv("LLM_MODE", "live").strip().lower()
SCRUTINY_THRESHOLD = 10000
MAX_APPROVAL_ATTEMPTS = 2
AMOUNT_TOLERANCE = "0.01"

XAI_ENV_NAMES = ("XAI_API_KEY", "GROK_API_KEY")
GEMINI_ENV_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY")

FOREIGN_PREFIXES = {
    "crsr_": "cursor",
    "sk-or-": "openrouter",
    "sk-proj-": "openai",
    "sk-ant-": "anthropic",
    "gsk_": "groq",
    "AIza": "gemini",
    "AQ.": "gemini",
}

PROVIDER_HELP = {
    "cursor": "Cursor keys cannot call model APIs. Use an xAI or Gemini key instead.",
    "openai": "This looks like an OpenAI/ChatGPT API key. Use XAI_API_KEY or GEMINI_API_KEY.",
    "gemini": "This looks like a Gemini key. Set GEMINI_API_KEY and LLM_MODE=gemini.",
    "groq": "Groq is not Grok. Use XAI_API_KEY for Grok or GEMINI_API_KEY for Gemini.",
    "openrouter": "This looks like an OpenRouter key. Use XAI_API_KEY or GEMINI_API_KEY.",
    "anthropic": "This looks like an Anthropic key. Use XAI_API_KEY or GEMINI_API_KEY.",
}


@dataclass(frozen=True)
class ResolvedApiKey:
    value: str
    source: str | None
    provider: str
    usable_for_xai: bool
    usable_for_gemini: bool = False
    error: str | None = None


def normalize_api_key(raw: str | None) -> str:
    """Return a canonical API key string from common paste formats."""
    if raw is None:
        return ""
    text = str(raw).strip().strip("\"'`")
    text = text.replace("\r", "").replace("\n", "").strip()
    text = re.sub(
        r"^(?:export\s+)?(?:XAI_API_KEY|GROK_API_KEY|GEMINI_API_KEY|GOOGLE_API_KEY)\s*=\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = text.strip().strip("\"'`")
    if text.lower().startswith("bearer "):
        text = text[7:].strip()
    return text.strip()


def classify_api_key(key: str) -> str:
    if not key:
        return "missing"
    for prefix, provider in FOREIGN_PREFIXES.items():
        if key.startswith(prefix):
            return provider
    if key.startswith("sk-") and not key.startswith("sk-or-"):
        return "openai"
    if key.startswith("xai-"):
        return "xai"
    return "unknown"


def _first_env(names: tuple[str, ...]) -> tuple[str, str | None]:
    for name in names:
        candidate = os.getenv(name)
        if candidate:
            return candidate, name
    return "", None


def resolve_xai_api_key(explicit: str | None = None) -> ResolvedApiKey:
    source = None
    raw = explicit
    if raw is None:
        raw, source = _first_env(XAI_ENV_NAMES)
    key = normalize_api_key(raw)
    provider = classify_api_key(key)
    if provider == "missing":
        return ResolvedApiKey(
            value="",
            source=source,
            provider=provider,
            usable_for_xai=False,
            error=(
                "LLM_MODE=live requires an xAI API key. Set XAI_API_KEY or GROK_API_KEY. "
                "Create a key at https://console.x.ai, or use --gemini with GEMINI_API_KEY for testing."
            ),
        )
    if provider == "gemini":
        return ResolvedApiKey(
            value=key,
            source=source,
            provider=provider,
            usable_for_xai=False,
            usable_for_gemini=True,
            error=PROVIDER_HELP["gemini"],
        )
    if provider in PROVIDER_HELP:
        return ResolvedApiKey(
            value=key,
            source=source,
            provider=provider,
            usable_for_xai=False,
            error=PROVIDER_HELP[provider],
        )
    return ResolvedApiKey(
        value=key,
        source=source,
        provider=provider,
        usable_for_xai=True,
    )


def resolve_gemini_api_key(explicit: str | None = None) -> ResolvedApiKey:
    source = None
    raw = explicit
    if raw is None:
        raw, source = _first_env(GEMINI_ENV_NAMES)
        if not normalize_api_key(raw):
            for name in XAI_ENV_NAMES:
                candidate = normalize_api_key(os.getenv(name))
                if classify_api_key(candidate) == "gemini":
                    raw, source = candidate, name
                    break
    key = normalize_api_key(raw)
    provider = classify_api_key(key)
    if provider == "missing":
        return ResolvedApiKey(
            value="",
            source=source,
            provider=provider,
            usable_for_xai=False,
            usable_for_gemini=False,
            error=(
                "LLM_MODE=gemini requires GEMINI_API_KEY or GOOGLE_API_KEY. "
                "Create a key at https://aistudio.google.com/api-keys."
            ),
        )
    if provider in {"cursor", "openai", "groq", "openrouter", "anthropic", "xai"}:
        return ResolvedApiKey(
            value=key,
            source=source,
            provider=provider,
            usable_for_xai=provider == "xai",
            usable_for_gemini=False,
            error=PROVIDER_HELP.get(provider, "This key is not a Gemini key."),
        )
    return ResolvedApiKey(
        value=key,
        source=source,
        provider="gemini",
        usable_for_xai=False,
        usable_for_gemini=True,
    )


_RESOLVED_XAI_KEY = resolve_xai_api_key()
XAI_API_KEY = _RESOLVED_XAI_KEY.value
XAI_API_KEY_SOURCE = _RESOLVED_XAI_KEY.source
XAI_MODEL = os.getenv("XAI_MODEL", "grok-3").strip().strip("\"'")
_RESOLVED_GEMINI_KEY = resolve_gemini_api_key()
GEMINI_API_KEY = _RESOLVED_GEMINI_KEY.value
GEMINI_API_KEY_SOURCE = _RESOLVED_GEMINI_KEY.source
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip().strip("\"'")
GEMINI_FALLBACK_MODELS = [
    name.strip()
    for name in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash",
    ).split(",")
    if name.strip()
]
