from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .pipeline import date_es
from .repo import PackageRec
from .storage import fix_legacy_url

RESULTS_LINE = "Resultados: vistas __, DMs __, citas __"


@dataclass
class Block:
    """Un paso del paquete. kind: header | image | note | copy. Mismo orden en WhatsApp y en el panel."""

    kind: str
    label: str
    text: str = ""
    url: str | None = None
    media: str = "image"
    number: int | None = None
    warning: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _hashtags(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(v).strip() for v in value if str(v).strip())
    return str(value or "").strip()


CHANGE_LABELS = {
    "post.caption": "caption", "post.caption_short": "caption corta", "post.on_screen_text": "texto en pantalla",
    "post.alt_text": "texto alternativo", "stories.0.text": "story 1", "stories.1.text": "story 2",
    "stories.2.text": "story 3", "whatsapp_message": "WhatsApp", "dm_reply": "respuesta de DM",
}


def _change_label(path: str) -> str:
    if path.startswith("brief."):
        return f"prompt de imagen {path[6:]}"
    if path.startswith("video."):
        return f"prompt de video {path[6:]}"
    return CHANGE_LABELS.get(path, path)


def review_block(review: dict[str, Any]) -> Block:
    s = review.get("scores") or {}
    scores = (f"Realismo {s.get('realismo', '-')} · Emoción {s.get('emocion', '-')} · "
              f"Venta {s.get('venta', '-')} · Biblia {s.get('biblia', '-')}")
    if review.get("passed"):
        verdict = "Aprobó lo que escribió Claude."
    else:
        changed = ", ".join(_change_label(c) for c in review.get("changed") or []) or "nada (sus cambios rompían reglas)"
        verdict = f"Corrigió: {changed}."
    text = f"{scores}\n{verdict}"
    if review.get("notes"):
        text += f"\n{review['notes']}"
    return Block("note", f"Revisión de marketing · Gemini ({review.get('model') or 'Neon'})", text,
                 meta={"review": True, "passed": bool(review.get("passed"))})


def package_blocks(package: PackageRec, cfg: Config, dm_times: str | None = None) -> list[Block]:
    data = package.data or {}
    pkg = data.get("package") or {}
    winner = (data.get("curation") or {}).get("winner") or {}
    post = pkg.get("post") or {}
    keyword = package.keyword or str(winner.get("keyword") or "")
    minutes = winner.get("gil_minutes")
    header = (
        f"HOY · {date_es(package.date)} · {data.get('phase') or 'sin fase'} · palabra clave: {keyword} · "
        f"{package.score}/100" + (f" · {minutes} min" if minutes else "")
    )
    header_text = f"Panel: {cfg.panel_url}/p/{package.date.isoformat()}"
    if package.warnings:
        header_text += "\n" + "\n".join(f"⚠ {w}" for w in package.warnings)
    blocks = [Block("header", header, header_text)]
    review = data.get("review")

    images = data.get("images") or [
        {"slot": b["slot"], "label": b["slot"], "source": b["source"], "url": None,
         "video_brief_en": b.get("video_brief_en"), "video_prompt_en": b.get("video_prompt_en")}
        for b in pkg.get("briefs") or []
    ]
    for number, image in enumerate(images, start=1):
        label = image.get("label") or image["slot"]
        if image.get("source") == "video_manual":
            text = str(image.get("video_prompt_en") or image.get("video_brief_en") or "")
            blocks.append(Block("copy", f"{number}. {label} · video: pega este prompt en Gemini chat "
                                        f"({len(text.split())} palabras, no se genera)", text,
                                number=number, meta={"gemini": True}))
            continue
        if image.get("source") == "screen_recording":
            blocks.append(Block("note", f"{label} · grabación de pantalla de valacjoyas.com",
                                str(image.get("steps") or pkg.get("screen_recording_steps") or ""), number=number))
        elif image.get("url"):
            suffix = {"real": " · tu material", "catalog": " · foto de la tienda"}.get(image.get("source"), "")
            blocks.append(Block("image", f"{number}. {label}{suffix}", url=fix_legacy_url(cfg, image["url"]),
                                media=image.get("kind") or "image", number=number, warning=image.get("warning"),
                                meta={"source": image.get("source")}))
        else:
            blocks.append(Block("note", f"{number}. {label} · imagen pendiente",
                                image.get("warning") or "Aún no se genera.", number=number))
        if image.get("video_brief_en") and image.get("source") != "video_manual":
            blocks.append(Block("copy", f"{label} · brief de video (referencia, la IA no lo genera)",
                                image["video_brief_en"]))
    if isinstance(review, dict) and review.get("scores"):
        blocks.append(review_block(review))

    blocks.append(Block(
        "note", "Post",
        f"Publica a las {post.get('publish_time') or winner.get('publish_time') or cfg.publish_time_default}"
        f" · formato: {post.get('format') or 'imagen'} · música: {post.get('music') or 'libre'}"
        f" · texto en pantalla: {post.get('on_screen_seconds') or '0–3 s'}",
    ))
    for key, label in (
        ("on_screen_text", "Texto en pantalla · escríbelo sobre la imagen/reel"),
        ("caption", "Caption · pégalo en el post"),
        ("caption_short", "Caption corta · si prefieres la versión breve"),
    ):
        if post.get(key):
            blocks.append(Block("copy", label, str(post[key])))
    if post.get("hashtags"):
        blocks.append(Block("copy", "Hashtags · al final del caption", _hashtags(post["hashtags"])))
    if post.get("alt_text"):
        blocks.append(Block("copy", "Texto alternativo · Configuración avanzada > Accesibilidad", str(post["alt_text"])))

    for story in pkg.get("stories") or []:
        blocks.append(Block(
            "copy",
            f"Story {story.get('n')} · sticker: {story.get('sticker') or 'ninguno'} · visual: {story.get('visual') or '-'}",
            str(story.get("text") or ""),
        ))
    if pkg.get("whatsapp_message"):
        blocks.append(Block("copy", "WhatsApp del día · cambia [Nombre] antes de enviar", pkg["whatsapp_message"],
                            meta={"share": True}))
    if pkg.get("dm_reply"):
        blocks.append(Block("copy", f"Respuesta guardada para DMs con {keyword} · revisa DMs a las "
                                    f"{dm_times or cfg.dm_check_times}", pkg["dm_reply"], meta={"share": True}))
    blocks.append(Block("copy", "Cuando tengas números: copia, llena y mándamelo", RESULTS_LINE))
    blocks.append(Block("note", "Por qué ganó",
                        f"{pkg.get('why_line') or winner.get('why_won') or ''}\nRevisa en 48 h: {winner.get('metric_48h') or '-'}"))

    weekly = pkg.get("weekly")
    if isinstance(weekly, dict):
        blocks.append(Block(
            "note", "Revisión semanal",
            f"{weekly.get('summary') or ''}\nGanó: {weekly.get('winner_of_week') or '-'}\n"
            f"Ajuste: {weekly.get('adjustment') or '-'}\nFoco: {weekly.get('focus_next_week') or '-'}",
        ))
        juan = weekly.get("juan_piece") or {}
        if juan.get("caption"):
            blocks.append(Block("copy", f"Pieza para Juan · reel del {juan.get('package_date') or '-'} · "
                                        f"palabra clave {juan.get('keyword') or keyword}", str(juan["caption"])))
    return blocks
