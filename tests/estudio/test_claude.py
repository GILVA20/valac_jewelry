"""Texto con Claude Opus 5.5, imágenes con Gemini, y respaldo a Gemini si Claude falla."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from valac_estudio import pipeline
from valac_estudio.config import Config, ConfigError
from valac_estudio.llm import (
    CLAUDE_MAX_TOKENS,
    ClaudeProvider,
    FakeProvider,
    GeminiProvider,
    HybridProvider,
    LLMError,
    build_provider,
)

from .conftest import make_env

pytestmark = pytest.mark.unit

CFG = SimpleNamespace(claude_model="claude-opus-5-5", anthropic_api_key="k")


class _Messages:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        text, stop = item if isinstance(item, tuple) else (item, "end_turn")
        return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="..."),
                                        SimpleNamespace(type="text", text=text)], stop_reason=stop)


def _claude(replies):
    messages = _Messages(replies)
    return ClaudeProvider(CFG, client=SimpleNamespace(messages=messages)), messages


def test_claude_json_request_and_tolerant_parsing():
    provider, messages = _claude(['Aquí está el JSON:\n```json\n{"a": 1}\n```'])
    assert provider.generate_json("SYS", "haz la curaduría", "weekly") == {"a": 1}
    call = messages.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["system"] == "SYS" and call["max_tokens"] == CLAUDE_MAX_TOKENS
    assert "FORMA JSON EXACTA" in call["messages"][0]["content"] and call["messages"][0]["role"] == "user"
    provider, _ = _claude(['Claro. {"winner": {"pillar": "pieza"}} Espero que sirva.'])
    assert provider.generate_json("s", "u", "curation") == {"winner": {"pillar": "pieza"}}


def test_claude_invalid_json_retries_once_then_fails():
    provider, messages = _claude(["no es json", '{"ok": true}'])
    assert provider.generate_json("s", "u", "weekly") == {"ok": True}
    assert "no era JSON válido" in messages.calls[1]["messages"][0]["content"]
    provider, _ = _claude(["x", "y"])
    with pytest.raises(LLMError, match="dos veces"):
        provider.generate_json("s", "u", "weekly")


def test_claude_truncated_or_empty_answers_are_errors():
    provider, _ = _claude([('{"a": ', "max_tokens")])
    with pytest.raises(LLMError, match="cortó la respuesta"):
        provider.generate_text("s", "u")
    provider, _ = _claude(["   "])
    with pytest.raises(LLMError, match="vacío"):
        provider.generate_text("s", "u")


class AnthropicLikeError(Exception):
    pass


AnthropicLikeError.__module__ = "anthropic._exceptions"  # así clasifica el híbrido los errores del SDK


class Visual(FakeProvider):
    pass


def test_hybrid_routes_text_to_claude_and_images_to_gemini():
    claude, _ = _claude(['{"from": "claude"}'])
    visual = Visual()
    hybrid = HybridProvider(text=claude, visual=visual, fallback=visual)
    assert hybrid.generate_json("s", "u", "weekly") == {"from": "claude"}
    assert hybrid.generate_image("p", "4:5").startswith(b"\x89PNG")
    hybrid.check_image(b"x", "c")
    hybrid.describe_media(b"x", "image/png")
    assert [c[0] for c in visual.calls] == ["image", "check", "describe"]
    assert hybrid.drain_notices() == []


@pytest.mark.parametrize("error", [AnthropicLikeError("529 overloaded_error"), LLMError("cortó la respuesta")])
def test_hybrid_falls_back_to_gemini_with_visible_notice(error):
    claude, _ = _claude([error])
    gemini = FakeProvider()
    hybrid = HybridProvider(text=claude, visual=gemini, fallback=gemini)
    assert "winner" in hybrid.generate_json("s", "u", "curation")
    notices = hybrid.drain_notices()
    assert len(notices) == 1 and notices[0].startswith("Claude no respondió") and "Gemini" in notices[0]
    assert hybrid.drain_notices() == []


def test_hybrid_does_not_hide_programming_errors():
    claude, _ = _claude([KeyError("bug")])
    hybrid = HybridProvider(text=claude, visual=FakeProvider(), fallback=FakeProvider())
    with pytest.raises(KeyError):
        hybrid.generate_text("s", "u")


def test_pipeline_package_shows_fallback_warning(services):
    class FlakyClaude(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            if schema_hint == "package":
                raise AnthropicLikeError("credit balance is too low")
            return super().generate_json(system, user, schema_hint)

    services.llm = HybridProvider(text=FlakyClaude(), visual=FakeProvider(), fallback=FakeProvider())
    package = pipeline.generate(services, date(2026, 12, 11))
    assert package.status == "ready"
    assert any("Claude no respondió" in w and "credit balance" in w
               and "platform.claude.com/settings/billing" in w for w in package.warnings)


def test_build_provider_claude_requires_both_keys(tmp_path):
    cfg = Config.from_env(make_env(tmp_path, ESTUDIO_LLM_PROVIDER="claude", ANTHROPIC_API_KEY="a",
                                   GOOGLE_GENAI_API_KEY="g"))
    provider = build_provider(cfg)
    assert isinstance(provider, HybridProvider)
    assert isinstance(provider.text, ClaudeProvider) and isinstance(provider.visual, GeminiProvider)
    assert provider.fallback is provider.visual
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        build_provider(Config.from_env(make_env(tmp_path, ESTUDIO_LLM_PROVIDER="claude", GOOGLE_GENAI_API_KEY="g")))
    with pytest.raises(ConfigError, match="desconocido"):
        build_provider(Config.from_env(make_env(tmp_path, ESTUDIO_LLM_PROVIDER="gpt")))


def test_claude_is_the_default_and_config_reports_missing_keys(tmp_path):
    env = make_env(tmp_path)
    env.pop("ESTUDIO_LLM_PROVIDER")
    cfg = Config.from_env(env)
    assert (cfg.llm_provider, cfg.claude_model, cfg.text_model) == ("claude", "claude-opus-5-5", "gemini-4-neon")
    assert {"ANTHROPIC_API_KEY", "GOOGLE_GENAI_API_KEY"} <= set(cfg.missing_for_production())
