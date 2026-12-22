from config import classify_api_key, normalize_api_key, resolve_xai_api_key
from llm import LLMConfigError, require_live_key


def test_normalize_strips_quotes_bearer_and_assignment():
    assert normalize_api_key('  "xai-abc123"  ') == "xai-abc123"
    assert normalize_api_key("Bearer xai-abc123") == "xai-abc123"
    assert normalize_api_key("export XAI_API_KEY='xai-abc123'") == "xai-abc123"
    assert normalize_api_key("xai-abc\n123") == "xai-abc123"


def test_classify_rejects_foreign_keys():
    assert classify_api_key("crsr_example") == "cursor"
    assert classify_api_key("sk-proj-example") == "openai"
    assert classify_api_key("AIzaExample") == "gemini"
    assert classify_api_key("AQ.ExampleGeminiKey") == "gemini"
    assert classify_api_key("gsk_example") == "groq"
    assert classify_api_key("xai-example") == "xai"


def test_resolve_accepts_grok_alias(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("GROK_API_KEY", ' "xai-from-alias" ')
    resolved = resolve_xai_api_key()
    assert resolved.value == "xai-from-alias"
    assert resolved.source == "GROK_API_KEY"
    assert resolved.usable_for_xai


def test_live_mode_rejects_cursor_key(monkeypatch):
    monkeypatch.setattr("llm.LLM_MODE", "live")
    monkeypatch.setattr("llm.XAI_API_KEY", "crsr_not_a_grok_key")
    try:
        require_live_key()
        raised = False
        message = ""
    except LLMConfigError as exc:
        raised = True
        message = str(exc)
    assert raised
    assert "Cursor" in message


def test_gemini_mode_accepts_gemini_key(monkeypatch):
    monkeypatch.setattr("llm.LLM_MODE", "gemini")
    monkeypatch.setattr("llm.GEMINI_API_KEY", "AQ.example-gemini-key")
    require_live_key()


def test_gemini_mode_accepts_key_pasted_into_xai_slot(monkeypatch):
    from config import resolve_gemini_api_key

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("XAI_API_KEY", "AQ.example-gemini-key")
    resolved = resolve_gemini_api_key()
    assert resolved.usable_for_gemini
    assert resolved.source == "XAI_API_KEY"
