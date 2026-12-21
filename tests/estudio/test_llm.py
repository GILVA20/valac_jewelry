from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest

from valac_estudio.llm import (
    FakeProvider,
    GeminiProvider,
    LLMError,
    QuotaError,
    embed_context,
)

pytestmark = pytest.mark.unit


def test_fake_returns_png_and_retry_on_check():
    fake = FakeProvider()
    png = fake.generate_image("prompt", "9:16")
    assert png.startswith(b"\x89PNG")
    assert struct.unpack(">II", png[16:24]) == (36, 64)
    assert fake.check_image(png, "x")["pass"] is False
    assert fake.check_image(png, "x")["pass"] is True


def test_fake_curation_respects_restrictions():
    ctx = {
        "fecha": "2026-12-11",
        "restricciones": {
            "pilares_prohibidos": ["momento", "pieza"],
            "formatos_caption_validos": ["Micro-cuento en tercera persona", "segunda persona para él"],
            "formatos_caption_prohibidos": ["Micro-cuento en tercera persona"],
            "escenas_prohibidas": [],
        },
        "banco_escenas": ["escena a"],
        "material_real_sin_usar": [],
    }
    winner = FakeProvider().generate_json("s", embed_context(ctx), "curation")["winner"]
    assert winner["pillar"] == "proceso_privado"
    assert winner["caption_format"] == "segunda persona para él"


class FakeAPIError(Exception):
    def __init__(self, code: int):
        super().__init__(f"{code} RESOURCE_EXHAUSTED" if code == 429 else str(code))
        self.code = code


def _gemini(responses):
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    cfg = SimpleNamespace(text_model="t", vision_model="v", image_model="i", gemini_api_key="k")
    sleeps = []
    return GeminiProvider(cfg, client=client, sleep=sleeps.append), calls, sleeps


def test_gemini_backoff_then_success():
    provider, calls, sleeps = _gemini([FakeAPIError(429), FakeAPIError(429), SimpleNamespace(text='{"ok": 1}')])
    assert provider.generate_json("s", "u", "weekly") == {"ok": 1}
    assert sleeps == [4.0, 8.0]
    assert calls[0]["config"].response_mime_type == "application/json"


def test_gemini_quota_error_after_three_attempts():
    provider, _, _ = _gemini([FakeAPIError(429)] * 3)
    with pytest.raises(QuotaError):
        provider.generate_text("s", "u")


def test_gemini_retries_dropped_connection():
    import httpx

    dropped = httpx.RemoteProtocolError("peer closed connection without sending complete message body")
    provider, calls, sleeps = _gemini([dropped, FakeAPIError(503), SimpleNamespace(text='{"ok": 1}')])
    assert provider.generate_json("s", "u", "curation") == {"ok": 1}
    assert len(calls) == 3 and sleeps == [4.0, 8.0]
    provider, _, _ = _gemini([dropped] * 3)
    with pytest.raises(LLMError, match="cortó la conexión 3 veces"):
        provider.generate_text("s", "u")
    provider, calls, _ = _gemini([FakeAPIError(400)])
    with pytest.raises(FakeAPIError):  # un error de la petición no se reintenta
        provider.generate_text("s", "u")
    assert len(calls) == 1


def test_gemini_invalid_json_retries_once():
    provider, calls, _ = _gemini([SimpleNamespace(text="no json"), SimpleNamespace(text=json.dumps({"a": 2}))])
    assert provider.generate_json("s", "u", "weekly") == {"a": 2}
    assert "JSON válido" in calls[1]["contents"]
    provider, _, _ = _gemini([SimpleNamespace(text="x"), SimpleNamespace(text="y")])
    with pytest.raises(LLMError):
        provider.generate_json("s", "u", "weekly")


def test_gemini_image_reads_inline_bytes():
    part = SimpleNamespace(inline_data=SimpleNamespace(data=b"\x89PNGdata"))
    response = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])
    provider, calls, _ = _gemini([response])
    assert provider.generate_image("p", "4:5") == b"\x89PNGdata"
    assert calls[0]["config"].image_config.aspect_ratio == "4:5"
