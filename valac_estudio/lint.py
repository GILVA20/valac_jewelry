from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .knowledge import blacklist_items

EXCLAMATION_RE = re.compile(r"[!¡]")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001F5FF\U0001F600-\U0001F64F\U0001F680-\U0001F6FF\U0001F900-\U0001FAFF"
    "\u2600-\u26FF\u2700-\u27BF\U0001F1E6-\U0001F1FF]"
)

# Se evalúan sobre texto sin acentos y en minúsculas.
PRICE_PATTERNS: list[tuple[str, str]] = [
    ("precio", r"\bprecio\w*"),
    ("$", r"\$"),
    ("%", r"%"),
    ("descuento", r"\bdescuento\w*"),
    ("promo", r"\bpromo\w*"),
    ("oferta", r"\boferta\w*"),
    ("MSI", r"\bmsi\b"),
    ("kilates", r"\b[kq]ilate\w*"),
    ("gramos", r"\bgramo\w*"),
    ("10k/14k/18k", r"\b(?:10|14|18)\s?k(?:t|ts|ilates)?\b"),
    ("bañado", r"\bbanad[oa]s?\b"),
]

# Campos de texto que ve el cliente (rutas dentro del JSON del paquete).
CLIENT_FIELDS: list[str] = [
    "post.on_screen_text",
    "post.caption",
    "post.caption_short",
    "post.alt_text",
    "stories.0.text",
    "stories.1.text",
    "stories.2.text",
    "whatsapp_message",
    "dm_reply",
    "weekly.juan_piece.caption",
]
CAPTION_FIELDS = {"post.caption", "post.caption_short", "weekly.juan_piece.caption", "caption"}


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").lower()


@dataclass(frozen=True)
class Violation:
    field: str
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.field}: {self.rule} ({self.detail})"


def _tokens_regex(text: str) -> str:
    tokens = re.findall(r"\w+|[^\w\s]", fold(text))
    return r"\s*".join((r"\b" + re.escape(t)) if t[0].isalnum() else re.escape(t) for t in tokens)


def _phrase_regex(phrase: str) -> re.Pattern[str]:
    parts = re.split(r"\b[XY]\b", phrase)
    pieces: list[str] = []
    for i, part in enumerate(parts):
        if part.strip():
            pieces.append(_tokens_regex(part))
        if i < len(parts) - 1:
            pieces.append(r"[^.\n]{1,80}?")
    body = r"\s*".join(pieces)
    if len(parts) == 1:
        single_word = len(re.findall(r"\w+", phrase)) == 1
        body += r"(?:s|es|n|r|ron)?\b" if single_word else (r"\b" if fold(phrase)[-1:].isalnum() else "")
    return re.compile(body)


class Linter:
    def __init__(self, copy_text: str) -> None:
        self.blacklist: list[tuple[str, re.Pattern[str]]] = [
            (item, _phrase_regex(item)) for item in blacklist_items(copy_text)
        ]
        self.price = [(label, re.compile(p)) for label, p in PRICE_PATTERNS]

    def lint_text(self, field: str, text: str) -> list[Violation]:
        if not text:
            return []
        found: list[Violation] = []
        if EXCLAMATION_RE.search(text):
            found.append(Violation(field, "signos de exclamación", "quítalos todos"))
        emojis = EMOJI_RE.findall(text)
        if len(emojis) > 1:
            found.append(Violation(field, "más de 1 emoji", f"tiene {len(emojis)}"))
        folded = fold(text)
        for label, pattern in self.price:
            if pattern.search(folded):
                found.append(Violation(field, "precio/descuento/material prohibido", label))
        for item, pattern in self.blacklist:
            if pattern.search(folded):
                found.append(Violation(field, "frase de la lista negra", item))
        for sentence in re.split(r"[.\n;:]", folded):
            adverbs = [w for w in re.findall(r"\b\w+mente\b", sentence) if len(w) > 6]
            if len(adverbs) >= 2:
                found.append(Violation(field, "lista negra: adverbios en -mente apilados", ", ".join(adverbs)))
                break
        if field in CAPTION_FIELDS:
            first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            if first.startswith("¿"):
                found.append(Violation(field, "lista negra: pregunta retórica de apertura", first[:60]))
        return found

    def lint_fields(self, fields: dict[str, str]) -> list[Violation]:
        violations: list[Violation] = []
        for field, text in fields.items():
            violations.extend(self.lint_text(field, text))
        return violations


def get_path(data: Any, path: str) -> Any:
    current = data
    for key in path.split("."):
        if isinstance(current, list):
            index = int(key)
            if index >= len(current):
                return None
            current = current[index]
        elif isinstance(current, dict):
            current = current.get(key)
        else:
            return None
        if current is None:
            return None
    return current


def set_path(data: Any, path: str, value: Any) -> None:
    keys = path.split(".")
    current = data
    for key in keys[:-1]:
        current = current[int(key)] if isinstance(current, list) else current[key]
    last = keys[-1]
    if isinstance(current, list):
        current[int(last)] = value
    else:
        current[last] = value


def client_fields(package_json: dict[str, Any]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for path in CLIENT_FIELDS:
        value = get_path(package_json, path)
        if isinstance(value, str) and value.strip():
            fields[path] = value
    return fields
