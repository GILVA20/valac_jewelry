from __future__ import annotations

import json
import logging
import re
import struct
import time
import zlib
from collections.abc import Callable
from hashlib import sha256
from typing import Any

from .config import Config, ConfigError

log = logging.getLogger(__name__)

CONTEXT_START = "<<CONTEXTO_JSON>>"
CONTEXT_END = "<<FIN_CONTEXTO_JSON>>"


class LLMError(RuntimeError):
    pass


class QuotaError(LLMError):
    pass


class BillingError(QuotaError):
    """Sin saldo/facturación en Google AI Studio: no se arregla esperando, no se reintenta."""


def embed_context(data: dict[str, Any]) -> str:
    return f"{CONTEXT_START}\n{json.dumps(data, ensure_ascii=False, indent=1, default=str)}\n{CONTEXT_END}"


def extract_context(text: str) -> dict[str, Any]:
    match = re.search(re.escape(CONTEXT_START) + r"\s*(.*?)\s*" + re.escape(CONTEXT_END), text, re.S)
    return json.loads(match.group(1)) if match else {}


def parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.S)
    if fenced:
        cleaned = fenced.group(1)
    try:
        data = json.loads(cleaned)
    except ValueError:
        # Claude a veces antepone una línea ("Aquí está el JSON:"); se toma el objeto completo.
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise
        data = json.loads(cleaned[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("Se esperaba un objeto JSON")
    return data


def sniff_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


class Provider:
    def generate_json(self, system: str, user: str, schema_hint: str) -> dict[str, Any]:
        raise NotImplementedError

    def generate_text(self, system: str, user: str) -> str:
        raise NotImplementedError

    def generate_image(self, prompt: str, aspect_ratio: str) -> bytes:
        raise NotImplementedError

    def check_image(self, image_bytes: bytes, checklist_text: str) -> dict[str, Any]:
        raise NotImplementedError

    def describe_media(self, data: bytes, mime: str) -> str:
        raise NotImplementedError

    def review_json(self, system: str, user: str) -> dict[str, Any]:
        """Revisión de marketing de lo que escribió el proveedor de texto. Siempre la hace Gemini."""
        return self.generate_json(system, user, "review")

    @property
    def reviewer_model(self) -> str:
        cfg = getattr(self, "cfg", None)
        return getattr(cfg, "text_model", "") or type(self).__name__


def _shape_text(schema_hint: str) -> str:
    from .prompts import SHAPES

    return SHAPES.get(schema_hint, schema_hint)


CHECK_PROMPT = (
    "You are the quality controller of VALAC's visual bible. Inspect the image against the checklist "
    "and the brief below. Be strict: a single failed point means pass=false. Gil rejects anything that looks "
    "AI-generated or that shows an object without a human moment, so judge points (11) and (12) as a photo editor "
    "would.\n"
    'Return only JSON: {"pass": bool, "failed_points": [str], "fix_instruction": str}. '
    "fix_instruction is one short English instruction for the image model that fixes every failed point.\n\n"
)

DESCRIBE_PROMPT = (
    "Describe en español, en 2 o 3 líneas, este material real de VALAC Joyas para decidir si sirve como "
    "contenido de Instagram: qué pieza se ve, en qué mano o superficie, la luz, el encuadre y si hay rostros "
    "identificables. Sin adjetivos de venta."
)


class GeminiProvider(Provider):
    def __init__(self, cfg: Config, client: Any = None, sleep: Callable[[float], None] = time.sleep) -> None:
        from google.genai import types

        if client is None:
            if not cfg.gemini_api_key:
                raise ConfigError("Falta GOOGLE_GENAI_API_KEY (o usa ESTUDIO_LLM_PROVIDER=fake)")
            from google import genai

            client = genai.Client(api_key=cfg.gemini_api_key)
        self.client = client
        self.types = types
        self.cfg = cfg
        self.sleep = sleep

    def _call(self, **kwargs: Any) -> Any:
        delay = 4.0
        for attempt in range(1, 4):
            try:
                return self.client.models.generate_content(**kwargs)
            except Exception as exc:
                if _is_billing_error(exc):
                    raise BillingError(
                        f"Gemini sin saldo (402) en {kwargs.get('model')}: los créditos prepagados del proyecto se "
                        "agotaron. Recarga en Google AI Studio → https://ai.studio/projects (Billing)."
                    ) from exc
                transient = _is_transient_error(exc)
                if not transient and not _is_quota_error(exc):
                    raise
                if attempt == 3:
                    if transient:
                        raise LLMError(
                            f"Gemini cortó la conexión 3 veces en {kwargs.get('model')} "
                            f"({type(exc).__name__}). Es un problema de Google; vuelve a intentar en unos minutos."
                        ) from exc
                    raise QuotaError(
                        f"Gemini sin cuota (429/RESOURCE_EXHAUSTED) en {kwargs.get('model')} tras 3 intentos. "
                        "Revisa el consumo en Google AI Studio o espera a que se renueve la cuota."
                    ) from exc
                log.warning("Gemini %s en %s, reintento %s en %.0f s",
                            type(exc).__name__ if transient else "429", kwargs.get("model"), attempt + 1, delay)
                self.sleep(delay)
                delay *= 2
        raise AssertionError("inalcanzable")

    def generate_json(self, system: str, user: str, schema_hint: str) -> dict[str, Any]:
        config = self.types.GenerateContentConfig(
            system_instruction=system, response_mime_type="application/json", temperature=0.9
        )
        prompt = f"{user}\n\nFORMA JSON EXACTA:\n{_shape_text(schema_hint)}"
        response = self._call(model=self.cfg.text_model, contents=prompt, config=config)
        try:
            return parse_json(response.text or "")
        except (ValueError, TypeError):
            log.warning("JSON inválido de %s, reintento", self.cfg.text_model)
        response = self._call(
            model=self.cfg.text_model,
            contents=prompt + "\n\nTu respuesta anterior no era JSON válido. Responde solo JSON válido.",
            config=config,
        )
        try:
            return parse_json(response.text or "")
        except (ValueError, TypeError) as exc:
            raise LLMError(f"{self.cfg.text_model} devolvió JSON inválido dos veces") from exc

    def generate_text(self, system: str, user: str) -> str:
        config = self.types.GenerateContentConfig(system_instruction=system, temperature=0.9)
        response = self._call(model=self.cfg.text_model, contents=user, config=config)
        text = (response.text or "").strip()
        if not text:
            raise LLMError(f"{self.cfg.text_model} devolvió texto vacío")
        return text

    def generate_image(self, prompt: str, aspect_ratio: str) -> bytes:
        try:
            config = self.types.GenerateContentConfig(
                response_modalities=["IMAGE"], image_config=self.types.ImageConfig(aspect_ratio=aspect_ratio)
            )
            contents = prompt
        except (AttributeError, TypeError, ValueError):
            log.warning("El SDK no acepta image_config; el aspect ratio va en el prompt")
            config = self.types.GenerateContentConfig(response_modalities=["IMAGE"])
            contents = f"{prompt}\n\nAspect ratio: {aspect_ratio} (vertical)."
        response = self._call(model=self.cfg.image_model, contents=contents, config=config)
        for candidate in response.candidates or []:
            for part in getattr(candidate.content, "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                if inline is not None and inline.data:
                    return inline.data
        raise LLMError(f"{self.cfg.image_model} no devolvió imagen (posible bloqueo de seguridad)")

    def check_image(self, image_bytes: bytes, checklist_text: str) -> dict[str, Any]:
        config = self.types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1)
        response = self._call(
            model=self.cfg.vision_model,
            contents=[
                self.types.Part.from_bytes(data=image_bytes, mime_type=sniff_image_mime(image_bytes)),
                CHECK_PROMPT + checklist_text,
            ],
            config=config,
        )
        try:
            data = parse_json(response.text or "")
        except (ValueError, TypeError) as exc:
            raise LLMError(f"{self.cfg.vision_model} devolvió un chequeo ilegible") from exc
        return {
            "pass": bool(data.get("pass")),
            "failed_points": [str(p) for p in data.get("failed_points") or []],
            "fix_instruction": str(data.get("fix_instruction") or ""),
        }

    def describe_media(self, data: bytes, mime: str) -> str:
        response = self._call(
            model=self.cfg.vision_model,
            contents=[self.types.Part.from_bytes(data=data, mime_type=mime), DESCRIBE_PROMPT],
        )
        return (response.text or "").strip()


def _is_billing_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    text = str(exc).lower()
    return code == 402 or "prepayment credits" in text or ("billing" in text and "exhausted" in text)


def _is_quota_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return code == 429 or "RESOURCE_EXHAUSTED" in str(exc)


def _is_transient_error(exc: Exception) -> bool:
    """Conexión cortada, timeout o 5xx de Google: vale la pena reintentar la misma llamada."""
    import httpx

    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return isinstance(exc, httpx.TransportError) or code in (500, 502, 503, 504)


# ---------------------------------------------------------------- proveedor falso

PILLAR_ORDER = ["momento", "pieza", "proceso_privado", "web_vitrina", "prueba_social"]

FAKE_CAPTION = (
    "Él no había probado bocado desde las cuatro de la tarde.\n"
    "En la cocina alguien recalentaba el bacalao y discutía por el hielo.\n"
    "Sacó la caja del saco antes del brindis, con los dedos fríos.\n"
    "Ella no miró adentro. Lo miró a él.\n"
    "Cita privada — link en perfil."
)

NEON_CAPTION = (
    "Tenía la caja en el saco desde las cuatro.\n"
    "Nadie en la cena lo notó; ella tampoco, todavía.\n"
    "Cita privada — link en perfil."
)

# Captions de referencia del doble de pruebas para fechas con objetivo comercial (originales, no salida de Gemini).
SEASONAL_CAPTIONS: dict[str, str] = {
    "diciembre": (
        "Él no había probado bocado desde las cuatro de la tarde.\n"
        "Lleva semanas ensayando cómo pedirle que se case con él, y ella solo nota que hoy no se despega de su mano.\n"
        "Si este diciembre vas a dar el paso, escríbenos por DM y consulta disponibilidad y tiempos, "
        "o agenda una cita privada para diseñar el anillo."
    ),
    "enero": (
        "Ella cree que febrero será una cena cualquiera.\n"
        "Él ya sabe cómo quiere pedirle que se case con él el 14 de febrero y prefiere decidirlo con calma.\n"
        "Escríbenos por WhatsApp para consultar tiempos y agendar una cita privada con anticipación."
    ),
}


NEON_SEASONAL_CAPTIONS: dict[str, str] = {
    "diciembre": (
        "Tenía la caja en el saco desde las cuatro y ensayó cuatro veces cómo pedirle que se case con él.\n"
        "Ella todavía no sabe que esta noche cambia todo.\n"
        "Si vas a dar el paso este diciembre, escríbenos por WhatsApp y consulta disponibilidad y tiempos."
    ),
    "enero": (
        "Febrero todavía parece lejos, pero la pedida del 14 se prepara ahora.\n"
        "Ella lo notaría todo; él quiere que el momento salga sin prisa.\n"
        "Escríbenos por DM y consulta tiempos, o agenda una cita privada."
    ),
}


def _seasonal(objective: dict[str, Any] | None, base: str, table: dict[str, str] | None = None) -> str:
    if objective and objective.get("cta_obligatorio"):
        return (table or SEASONAL_CAPTIONS)[objective["temporada"]]
    return base


SEASONAL_SHORT: dict[str, str] = {
    "diciembre": "Si este diciembre vas a pedirle que se case contigo, escríbenos PEDIDA por DM y consulta "
                 "disponibilidad y tiempos.",
    "enero": "La pedida del 14 de febrero se prepara desde ahora. Escríbenos por DM y consulta tiempos.",
}
FAKE_SHORT = "Sacó la caja del saco antes del brindis.\nCita privada — link en perfil."


def _fake_field(objective: dict[str, Any] | None, field: str) -> str:
    if field in ("post.caption", "caption"):
        return _seasonal(objective, "Sacó la caja del saco antes del brindis.")
    if field == "post.caption_short":
        return _seasonal(objective, FAKE_SHORT, SEASONAL_SHORT)
    return "Sacó la caja del saco antes del brindis."


def _fake_brief(slot: str, aspect: str) -> str:
    sections = [
        "FORMAT", "SCENE", "SUBJECT", "HANDS", "PIECE", "WARDROBE", "SET",
        "LIGHT", "CAMERA", "MOOD", "COMPOSITION", "TEXT", "NEGATIVES",
    ]
    filler = (
        "Quiet late evening in a minimalist San Pedro apartment, honed travertine surface, blue hour outside "
        "the window and one warm amber table lamp inside, soft falloff into deep shadow, Kodak Portra 400 grain"
    )
    return "\n".join(f"{name}: {slot} {aspect}. {filler}." for name in sections)


def _png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class FakeProvider(Provider):
    """Respuestas deterministas con la forma exacta del pipeline, sin red ni costo.

    review: "approve" (Neon aprueba), "reject" (reprueba y reescribe caption, story 3 y briefs) o "fail" (error).
    video_slot: slot que la curaduría propone como video (source=video_manual).
    """

    reviewer_model = "fake-neon"

    def __init__(self, fail_first_checks: int = 1, review: str = "approve", video_slot: str | None = None,
                 short_video_first: bool = False) -> None:
        self.fail_first_checks = fail_first_checks
        self.review = review
        self.video_slot = video_slot
        self.short_video_first = short_video_first
        self.calls: list[tuple[str, str]] = []

    def review_json(self, system: str, user: str) -> dict[str, Any]:
        self.calls.append(("review", ""))
        if self.review == "fail":
            raise LLMError("Gemini Neon no respondió")
        ctx = extract_context(user)
        if self.review == "approve":
            return {"scores": {"realismo": 9, "emocion": 9, "venta": 8, "biblia": 9},
                    "notes": "Se siente el momento y la palabra clave tiene razón de ser.",
                    "fields": {}, "briefs": {}, "video_prompts": {}}
        return {
            "scores": {"realismo": 6, "emocion": 8, "venta": 5, "biblia": 9},
            "notes": "El caption explicaba en vez de hacer sentir y la luz del feed se leía de render.",
            "fields": {"post.caption": _seasonal(ctx.get("objetivo_comercial"), NEON_CAPTION, NEON_SEASONAL_CAPTIONS),
                       "stories.2.text": "Escribe TALLA. Lo resolvemos sin que ella lo sepa.",
                       "campo.inventado": "no se aplica"},
            "briefs": {slot: _fake_brief(slot, "neon") + " Candid, unposed, caught between moments."
                       for slot in (ctx.get("briefs") or {})},
            "video_prompts": {slot: "too short" for slot in (ctx.get("video_prompts") or {})},
        }

    def generate_json(self, system: str, user: str, schema_hint: str) -> dict[str, Any]:
        self.calls.append(("json", schema_hint))
        ctx = extract_context(user)
        if schema_hint == "curation":
            return self._curation(ctx)
        if schema_hint == "package":
            return self._package(ctx)
        if schema_hint == "correction":
            objective = ctx.get("objetivo_comercial")
            return {"fields": {k: _fake_field(objective, k) for k in ctx.get("campos", {})}}
        if schema_hint == "weekly":
            return self._weekly(ctx)
        raise LLMError(f"FakeProvider no conoce la forma '{schema_hint}'")

    def generate_text(self, system: str, user: str) -> str:
        self.calls.append(("text", user[:40]))
        if user.startswith("Write the video prompt"):
            words = 300 if self.short_video_first and "previous version" not in user else 1250
            return " ".join(["Blue hour, his cold fingers rest on the closed navy box."] * (words // 10))
        return "Llevas tres semanas mirando su mano izquierda mientras maneja.\nCita privada — link en perfil."

    def generate_image(self, prompt: str, aspect_ratio: str) -> bytes:
        self.calls.append(("image", aspect_ratio))
        digest = sha256(prompt.encode("utf-8")).digest()
        width, height = (40, 50) if aspect_ratio == "4:5" else (36, 64)
        return _png(width, height, (digest[0], digest[1], digest[2]))

    def check_image(self, image_bytes: bytes, checklist_text: str) -> dict[str, Any]:
        self.calls.append(("check", ""))
        if self.fail_first_checks > 0:
            self.fail_first_checks -= 1
            return {
                "pass": False,
                "failed_points": ["(1) six fingers on the left hand"],
                "fix_instruction": "Show exactly five fingers on the left hand.",
            }
        return {"pass": True, "failed_points": [], "fix_instruction": ""}

    def describe_media(self, data: bytes, mime: str) -> str:
        self.calls.append(("describe", mime))
        return "Mano izquierda con solitario sobre travertino, luz de ventana lateral, sin rostro."

    def _curation(self, ctx: dict[str, Any]) -> dict[str, Any]:
        rules = ctx.get("restricciones", {})
        prohibited = set(rules.get("pilares_prohibidos", []))
        real_assets = ctx.get("material_real_sin_usar", [])
        catalog = [p for p in ctx.get("catalogo", []) if p.get("foto")]
        pillar = next(
            p for p in PILLAR_ORDER if p not in prohibited and (p != "prueba_social" or real_assets)
        )
        bad_formats = set(rules.get("formatos_caption_prohibidos", []))
        caption_format = next(
            f for f in rules.get("formatos_caption_validos", ["micro-cuento en tercera persona"])
            if f not in bad_formats and f != "expediente"
        )
        bad_scenes = set(rules.get("escenas_prohibidas", []))
        scene = next(
            (s for s in ctx.get("banco_escenas", []) if s not in bad_scenes), f"escena {ctx.get('fecha')}"
        )
        if pillar == "web_vitrina":
            material = {"type": "screen_recording", "asset_id": None, "product_id": None}
        elif pillar == "prueba_social":
            material = {"type": "real", "asset_id": real_assets[0]["id"], "product_id": None}
        elif pillar == "pieza" and catalog:
            material = {"type": "catalog", "asset_id": None, "product_id": catalog[0]["product_id"]}
        else:
            material = {"type": "ai", "asset_id": None, "product_id": None}
        scores = {"scroll": 14, "relevancia": 14, "dm": 23, "emocion": 14, "marca": 19, "factibilidad": 9}
        candidates = [
            {"concept": f"Concepto {i + 1}", "pillar": p, "scores": scores, "total": 93 - i * 4}
            for i, p in enumerate(PILLAR_ORDER)
        ]
        return {
            "phase": "Aún hay tiempo",
            "candidates": candidates,
            "winner": {
                "concept": "La caja en el saco antes del brindis",
                "pillar": pillar,
                "scene": scene,
                "caption_format": caption_format,
                "keyword": "TALLA",
                "material": material,
                "rounds": [84, 88, 91],
                "final_score": 91,
                "red_team": [
                    {"risk": "Se lee como cliché navideño", "fix": "Sin árbol en foco, solo la caja y la mano"},
                    {"risk": "Nadie lee el caption", "fix": "La idea vive en la imagen"},
                    {"risk": "No empuja al DM", "fix": "Story 3 con TALLA y sticker de WhatsApp"},
                ],
                "why_won": "Ataca el miedo a la talla con una escena concreta de diciembre.",
                "metric_48h": "DMs con TALLA sobre vistas del reel",
                "publish_time": ctx.get("hora_publicacion_default", "20:30"),
                "gil_minutes": 30,
            },
        }

    def _package(self, ctx: dict[str, Any]) -> dict[str, Any]:
        winner = ctx.get("winner", {})
        material = winner.get("material", {"type": "ai", "asset_id": None})
        feed_source = material.get("type", "ai")
        briefs = [
            {
                "slot": "feed",
                "aspect_ratio": "4:5",
                "source": feed_source,
                "asset_id": material.get("asset_id"),
                "product_id": material.get("product_id"),
                "brief_en": _fake_brief("feed", "4:5") if feed_source == "ai" else None,
                "video_brief_en": None,
            }
        ] + [
            {
                "slot": f"story{n}",
                "aspect_ratio": "9:16",
                "source": "ai",
                "asset_id": None,
                "brief_en": _fake_brief(f"story{n}", "9:16"),
                "video_brief_en": None,
            }
            for n in (1, 2, 3)
        ]
        for brief in briefs:
            if brief["slot"] == self.video_slot:
                brief.update(source="video_manual", brief_en=None,
                             video_brief_en="Slow push-in on his hand closing the navy box before the toast.")
        result: dict[str, Any] = {
            "post": {
                "format": "imagen 4:5",
                "publish_time": winner.get("publish_time", "20:30"),
                "on_screen_text": "Nadie se tiene que enterar.",
                "on_screen_seconds": "0–3 s",
                "music": "piano lento, instrumental",
                "caption": _seasonal(ctx.get("objetivo_comercial"), FAKE_CAPTION),
                "caption_short": _seasonal(ctx.get("objetivo_comercial"), FAKE_SHORT, SEASONAL_SHORT),
                "hashtags": ["#valacjoyas", "#anillodecompromiso", "#sanpedrogarzagarcia"],
                "alt_text": "Mano de hombre sacando una caja azul del saco junto a una mesa con copas.",
            },
            "stories": [
                {"n": 1, "text": "La talla se resuelve en secreto.", "sticker": "encuesta", "visual": "mano sin anillo"},
                {"n": 2, "text": "Ella no se entera hasta el momento.", "sticker": "ninguno", "visual": "estuche cerrado"},
                {"n": 3, "text": "Escribe TALLA y te explicamos cómo.", "sticker": "WhatsApp", "visual": "tarjeta"},
            ],
            "whatsapp_message": (
                "Hola [Nombre]. Me acordé de ti esta semana. Si alguien cercano piensa proponer en diciembre, "
                "con gusto lo atiendo en una cita privada. Gracias por confiar en VALAC."
            ),
            "dm_reply": (
                "Gracias por escribir. La talla la resolvemos sin que ella se entere. "
                "¿Te acomoda una cita privada de 45 minutos esta semana?"
            ),
            "why_line": "Ganó porque convierte el miedo a la talla en una escena que cualquiera reconoce.",
            "briefs": briefs,
            "screen_recording_steps": (
                "1. Abre valacjoyas.com en el celular. 2. Graba 8 s bajando lento por La Vitrina. "
                "3. Detente en el Solitario Aurea 2 s."
            )
            if feed_source == "screen_recording"
            else None,
            "weekly": None,
        }
        if ctx.get("es_domingo"):
            result["weekly"] = self._weekly(ctx)
        return result

    def _weekly(self, ctx: dict[str, Any]) -> dict[str, Any]:
        return {
            "summary": "Semana con 7 paquetes; el momento de compromiso generó más DMs.",
            "winner_of_week": "Reel desde el copiloto",
            "adjustment": "Subir la story 3 con la palabra clave antes de las 21:00.",
            "juan_piece": {
                "package_date": ctx.get("fecha"),
                "caption": "Llevas tres semanas mirando su mano izquierda mientras maneja.",
                "keyword": "TALLA",
            },
            "focus_next_week": "La última ventana: Vitrina y Regala la cita.",
        }


# ---------------------------------------------------------------- Claude (texto) + Gemini (imágenes)

CLAUDE_MAX_TOKENS = 16000  # el paquete con 4 briefs ronda 5-6K; debajo del límite del SDK sin streaming


class ClaudeProvider(Provider):
    """Curaduría y copy con Claude. No genera ni revisa imágenes (eso queda en Gemini)."""

    def __init__(self, cfg: Config, client: Any = None) -> None:
        if client is None:
            if not cfg.anthropic_api_key:
                raise ConfigError("Falta ANTHROPIC_API_KEY (o usa ESTUDIO_LLM_PROVIDER=gemini)")
            import anthropic

            client = anthropic.Anthropic(api_key=cfg.anthropic_api_key, max_retries=3, timeout=600)
        self.client = client
        self.cfg = cfg

    def _complete(self, system: str, user: str) -> str:
        message = self.client.messages.create(
            model=self.cfg.claude_model, max_tokens=CLAUDE_MAX_TOKENS, system=system,
            messages=[{"role": "user", "content": user}],
        )
        if getattr(message, "stop_reason", None) == "max_tokens":
            raise LLMError(f"{self.cfg.claude_model} cortó la respuesta al llegar a {CLAUDE_MAX_TOKENS} tokens")
        text = "".join(getattr(b, "text", "") for b in message.content if getattr(b, "type", "") == "text").strip()
        if not text:
            raise LLMError(f"{self.cfg.claude_model} devolvió texto vacío")
        return text

    def generate_json(self, system: str, user: str, schema_hint: str) -> dict[str, Any]:
        prompt = (f"{user}\n\nFORMA JSON EXACTA:\n{_shape_text(schema_hint)}\n\n"
                  "Responde solo con el objeto JSON, sin texto antes ni después.")
        try:
            return parse_json(self._complete(system, prompt))
        except (ValueError, TypeError):
            log.warning("JSON inválido de %s, reintento", self.cfg.claude_model)
        try:
            return parse_json(self._complete(system, prompt + "\n\nTu respuesta anterior no era JSON válido."))
        except (ValueError, TypeError) as exc:
            raise LLMError(f"{self.cfg.claude_model} devolvió JSON inválido dos veces") from exc

    def generate_text(self, system: str, user: str) -> str:
        return self._complete(system, user)


def _is_text_provider_failure(exc: Exception) -> bool:
    """Fallas del servicio (API, red, saldo, JSON); los bugs de programación no se esconden con el fallback."""
    return isinstance(exc, LLMError) or type(exc).__module__.split(".")[0] in {"anthropic", "httpx"}


class HybridProvider(Provider):
    """Texto con `text`; imágenes, chequeo visual y descripciones con `visual`. Si el texto falla, usa `fallback`."""

    def __init__(self, text: Provider, visual: Provider, fallback: Provider | None = None) -> None:
        self.text = text
        self.visual = visual
        self.fallback = fallback
        self.notices: list[str] = []

    def _text(self, method: str, *args: Any) -> Any:
        try:
            return getattr(self.text, method)(*args)
        except Exception as exc:
            if self.fallback is None or not _is_text_provider_failure(exc):
                raise
            reason = f"{type(exc).__name__}: {str(exc)[:140]}"
            log.warning("El proveedor de texto falló (%s); uso el de respaldo", reason)
            notice = f"Claude no respondió ({reason}); este texto se escribió con Gemini"
            if "credit" in str(exc).lower():
                notice += ". Recarga saldo de Claude en platform.claude.com/settings/billing"
            self.notices.append(notice)
            return getattr(self.fallback, method)(*args)

    def generate_json(self, system: str, user: str, schema_hint: str) -> dict[str, Any]:
        return self._text("generate_json", system, user, schema_hint)

    def generate_text(self, system: str, user: str) -> str:
        return self._text("generate_text", system, user)

    def generate_image(self, prompt: str, aspect_ratio: str) -> bytes:
        return self.visual.generate_image(prompt, aspect_ratio)

    def check_image(self, image_bytes: bytes, checklist_text: str) -> dict[str, Any]:
        return self.visual.check_image(image_bytes, checklist_text)

    def describe_media(self, data: bytes, mime: str) -> str:
        return self.visual.describe_media(data, mime)

    def review_json(self, system: str, user: str) -> dict[str, Any]:
        # Claude escribe, Gemini revisa: sin respaldo a Claude (no se revisa a sí mismo).
        return self.visual.review_json(system, user)

    @property
    def reviewer_model(self) -> str:
        return self.visual.reviewer_model

    def drain_notices(self) -> list[str]:
        notices, self.notices = list(dict.fromkeys(self.notices)), []
        return notices


def build_provider(cfg: Config) -> Provider:
    if cfg.llm_provider == "fake":
        return FakeProvider()
    if cfg.llm_provider == "gemini":
        return GeminiProvider(cfg)
    if cfg.llm_provider == "claude":
        gemini = GeminiProvider(cfg)
        return HybridProvider(text=ClaudeProvider(cfg), visual=gemini, fallback=gemini)
    raise ConfigError(f"ESTUDIO_LLM_PROVIDER desconocido: {cfg.llm_provider} (usa claude, gemini o fake)")
