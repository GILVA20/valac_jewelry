from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FILES: dict[str, str] = {
    "marca": "1_marca.md",
    "copy": "2_copy.md",
    "biblia": "3_biblia.md",
    "proceso": "4_proceso.md",
    "ruta": "5_ruta_default.md",
    "criterio": "6_criterio_gil.md",
}

# Orden de prioridad de AGENTS.md: 5_ruta > 2_copy > 3_biblia > 6_criterio > 4_proceso > 1_marca.
PRIORITY: list[str] = ["ruta", "copy", "biblia", "criterio", "proceso", "marca"]

TITLES: dict[str, str] = {
    "ruta": "5 · RUTA DEL MES (campaña activa)",
    "copy": "2 · MANUAL DE COPY",
    "biblia": "3 · BIBLIA VISUAL",
    "criterio": "6 · CRITERIO DE GIL (que no se vea IA, emoción, que venda, videos manuales)",
    "proceso": "4 · PROCESO DE CURADURÍA",
    "marca": "1 · MARCA Y ESTRATEGIA",
}

RUTA_SETTING_KEY = "ruta_mes"


class KnowledgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Knowledge:
    marca: str
    copy: str
    biblia: str
    proceso: str
    ruta: str
    ruta_source: str
    criterio: str = ""

    def get(self, key: str) -> str:
        return getattr(self, key)


def read_file(knowledge_dir: Path, key: str) -> str:
    path = knowledge_dir / FILES[key]
    if not path.is_file():
        raise KnowledgeError(f"Falta el archivo de knowledge: {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise KnowledgeError(f"El archivo de knowledge está vacío: {path}")
    return text


def load_knowledge(knowledge_dir: Path, ruta_override: str | None = None) -> Knowledge:
    texts = {key: read_file(knowledge_dir, key) for key in FILES}
    ruta_source = "default"
    if ruta_override and ruta_override.strip():
        texts["ruta"] = ruta_override.strip()
        ruta_source = "settings"
    return Knowledge(ruta_source=ruta_source, **texts)


def _section_lines(text: str, header_prefix: str) -> list[str]:
    """Líneas del bloque que sigue a un encabezado, hasta la siguiente línea en blanco."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().upper().startswith(header_prefix.upper()):
            block: list[str] = []
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    break
                block.append(nxt.strip())
            if block:
                return block
    raise KnowledgeError(f"No encontré la sección '{header_prefix}' en knowledge")


def blacklist_items(copy_text: str) -> list[str]:
    """Frases entre comillas de la LISTA NEGRA de 2_copy (incluye patrones con X/Y)."""
    block = " ".join(_section_lines(copy_text, "LISTA NEGRA"))
    items = re.findall(r"[\"“]([^\"”]+)[\"”]", block)
    if not items:
        raise KnowledgeError("La LISTA NEGRA de 2_copy no tiene frases entre comillas")
    return list(dict.fromkeys(i.strip() for i in items if i.strip()))


def caption_formats(copy_text: str) -> list[str]:
    block = " ".join(_section_lines(copy_text, "FORMATOS"))
    formats = [re.sub(r"\s*\(.*?\)\s*", " ", f).strip(" .") for f in block.split("·")]
    return [f for f in formats if f]


def scene_bank(copy_text: str) -> list[str]:
    block = " ".join(_section_lines(copy_text, "BANCO DE ESCENAS"))
    return [s.strip(" .") for s in block.split("·") if s.strip(" .")]


def self_check(biblia_text: str) -> str:
    match = re.search(r"^13\.\s.*?(?=^14\.\s|\Z)", biblia_text, flags=re.S | re.M)
    if not match:
        raise KnowledgeError("No encontré la sección 13 (self-check) en 3_biblia")
    return match.group(0).strip()


def image_check_additions(criterio_text: str) -> str:
    """Puntos (11) y (12) del criterio de Gil: que no se vea IA y que la emoción se lea en la imagen."""
    match = re.search(r"^IMAGE CHECK ADDITIONS\s*\n(.*)\Z", criterio_text, flags=re.S | re.M)
    text = match.group(1).strip() if match else ""
    if "(11)" not in text or "(12)" not in text:
        raise KnowledgeError("No encontré IMAGE CHECK ADDITIONS con los puntos (11) y (12) en 6_criterio_gil")
    return text
