from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Any

from . import progress
from .knowledge import image_check_additions, self_check
from .llm import sniff_image_mime
from .repo import AssetRec

log = logging.getLogger(__name__)

SLOT_LABELS = {"feed": "Feed", "story1": "Story 1", "story2": "Story 2", "story3": "Story 3"}
BIBLE_SUFFIX = "\n\nAPPLY THE VALAC VISUAL BIBLE."
MAX_ATTEMPTS = 3
# Slots que hace Gil a mano: no se genera imagen.
MANUAL_SOURCES = {"screen_recording", "video_manual"}
ALLOWED_MEDIA = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/3gpp": "3gp",
}
MAX_MEDIA_BYTES = 64 * 1024 * 1024
MAX_DESCRIBE_BYTES = 18 * 1024 * 1024
EXT_BY_MIME = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


class ImageError(RuntimeError):
    pass


def _checklist(knowledge: Any, brief: str) -> str:
    return (f"CHECKLIST (section 13 of the VALAC visual bible plus Gil's criteria):\n{self_check(knowledge.biblia)}\n"
            f"{image_check_additions(knowledge.criterio)}\n\nBRIEF:\n{brief}")


def _generate_checked(services: Any, knowledge: Any, base_prompt: str, aspect_ratio: str, path_prefix: str,
                      version: int, step_key: str | None = None, step_label: str = "") -> dict[str, Any]:
    checklist = _checklist(knowledge, base_prompt)
    prompt = base_prompt
    best: tuple[int, bytes, dict[str, Any]] | None = None
    attempts = 0
    passed = False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts = attempt
        if step_key:
            progress.step(step_key, step_label, f"intento {attempt}/{MAX_ATTEMPTS} · generando imagen")
        image = services.llm.generate_image(prompt, aspect_ratio)
        if step_key:
            progress.step(step_key, step_label, f"intento {attempt}/{MAX_ATTEMPTS} · autochequeo de la biblia visual")
        check = services.llm.check_image(image, checklist)
        failed = check.get("failed_points") or []
        passed = bool(check.get("pass")) and not failed
        if best is None or len(failed) < best[0] or passed:
            best = (len(failed), image, check)
        if passed:
            break
        if step_key and attempt < MAX_ATTEMPTS:
            progress.step(step_key, step_label, f"intento {attempt} no pasó: {'; '.join(failed)[:140]} · reintentando")
        prompt = f"{base_prompt}\n\nFIX FROM THE PREVIOUS ATTEMPT: {check.get('fix_instruction') or '; '.join(failed)}"
    assert best is not None
    _, image, check = best
    mime = sniff_image_mime(image)
    url = services.storage.upload(image, f"{path_prefix}-v{version}.{EXT_BY_MIME.get(mime, 'png')}", mime)
    warning = None if passed else "revisar: " + "; ".join(check.get("failed_points") or ["no pasó el autochequeo"])
    return {"url": url, "attempts": attempts, "warning": warning, "version": version}


def _product_photo(services: Any, product_id: Any) -> str | None:
    try:
        products = services.catalog.products(limit=None, ids=[int(product_id)])
    except (TypeError, ValueError):
        return None
    return products[0].photo if products else None


def render_package(services: Any, day: date, *, force: bool = False) -> list[dict[str, Any]]:
    """Genera/asigna el material de cada brief. Reanudable: no rehace slots que ya tienen resultado."""
    repo = services.repo
    package = repo.get_package(day)
    if package is None:
        raise ImageError(f"No hay paquete para {day}")
    knowledge = services.knowledge()
    data = dict(package.data)
    done = {i["slot"]: i for i in data.get("images") or [] if i.get("url") or i.get("source") in MANUAL_SOURCES}
    images: list[dict[str, Any]] = []
    briefs = data["package"]["briefs"]
    for number, brief in enumerate(briefs, start=1):
        slot = brief["slot"]
        key, label = f"img_{slot}", f"Imagen {number}/{len(briefs)} · {SLOT_LABELS[slot]}"
        if slot in done and not force:
            images.append(done[slot])
            progress.skip(key, label, "ya estaba lista")
            continue
        entry: dict[str, Any] = {
            "slot": slot,
            "label": SLOT_LABELS[slot],
            "aspect_ratio": brief["aspect_ratio"],
            "source": brief["source"],
            "asset_id": brief.get("asset_id"),
            "product_id": brief.get("product_id"),
            "video_brief_en": brief.get("video_brief_en"),
            "video_prompt_en": brief.get("video_prompt_en"),
            "url": None,
            "attempts": 0,
            "warning": None,
            "version": 0,
            "corrections": [],
        }
        if brief["source"] == "real":
            progress.step(key, label, "usando tu material real")
            asset = repo.get_asset(brief.get("asset_id"))
            if asset is None:
                entry["warning"] = f"No encontré el material real #{brief.get('asset_id')}"
            else:
                repo.mark_asset_used(asset.id, day)
                entry["url"] = asset.url
                entry["kind"] = asset.kind
        elif brief["source"] == "catalog":
            progress.step(key, label, "usando la foto de la tienda")
            entry["url"] = _product_photo(services, brief.get("product_id"))
            if not entry["url"]:
                entry["warning"] = f"El producto #{brief.get('product_id')} ya no tiene foto en la tienda"
        elif brief["source"] == "screen_recording":
            entry["steps"] = data["package"].get("screen_recording_steps")
            progress.skip(key, label, "grabación de pantalla: te toca a ti (pasos en el paquete)")
        elif brief["source"] == "video_manual":
            progress.skip(key, label, "video: no se genera; el prompt para Gemini chat está en el paquete")
        else:
            try:
                entry.update(_generate_checked(
                    services, knowledge, brief["brief_en"] + BIBLE_SUFFIX, brief["aspect_ratio"],
                    f"packages/{day.isoformat()}/{slot}", 1, step_key=key, step_label=label,
                ))
            except Exception as exc:
                log.exception("Falló la imagen %s de %s", slot, day)
                entry["warning"] = f"No se pudo generar: {str(exc)[:160]}"
        if brief["source"] not in MANUAL_SOURCES:
            if entry["warning"]:
                progress.step(key, label)
                progress.warn(key, entry["warning"][:220])
            else:
                progress.step(key, label)
                progress.done(key, "pasó el autochequeo" + (f" en el intento {entry['attempts']}"
                                                             if entry.get("attempts", 0) > 1 else "")
                              if brief["source"] == "ai" else "lista")
        images.append(entry)
        # Guarda tras cada imagen para reanudar si el proceso muere a la mitad.
        seen = {x["slot"] for x in images}
        data["images"] = images + [i for i in data.get("images") or [] if i["slot"] not in seen]
        package.data = data
        repo.save_package(package)
    data["images"] = images
    package.data = data
    repo.save_package(package)
    return images


def regenerate(services: Any, day: date, number: int, correction: str) -> dict[str, Any]:
    """'Corrige N: …' — mismo brief + la corrección; solo imágenes de IA (las fotos reales no se alteran)."""
    repo = services.repo
    package = repo.get_package(day)
    if package is None:
        raise ImageError(f"No hay paquete para {day}")
    data = dict(package.data)
    images = data.get("images") or []
    if not 1 <= number <= len(images):
        raise ImageError(f"El paquete tiene {len(images)} imágenes; no existe la {number}")
    entry = images[number - 1]
    if entry["source"] != "ai":
        raise ImageError(f"La imagen {number} es una foto real, del catálogo o grabación; no se altera")
    brief = next(b for b in data["package"]["briefs"] if b["slot"] == entry["slot"])
    prompt = (
        f"{brief['brief_en']}{BIBLE_SUFFIX}\n\nCHANGE ONLY THIS, KEEP EVERYTHING ELSE IDENTICAL "
        f"(composition, light, color, lens): {correction.strip()}"
    )
    result = _generate_checked(
        services, services.knowledge(), prompt, brief["aspect_ratio"], f"packages/{day.isoformat()}/{entry['slot']}",
        int(entry.get("version") or 1) + 1,
    )
    entry.update(result)
    entry["corrections"] = [*(entry.get("corrections") or []), correction.strip()]
    images[number - 1] = entry
    data["images"] = images
    package.data = data
    repo.save_package(package)
    return entry


def ingest_asset(services: Any, data: bytes, mime: str, user_description: str, source: str) -> AssetRec:
    mime = (mime or "").split(";")[0].strip().lower()
    if mime not in ALLOWED_MEDIA:
        raise ImageError(f"Tipo de archivo no permitido: {mime or 'desconocido'} (usa foto JPG/PNG/WEBP/HEIC o video MP4/MOV)")
    if not data:
        raise ImageError("El archivo llegó vacío")
    if len(data) > MAX_MEDIA_BYTES:
        raise ImageError(f"El archivo pesa {len(data) // (1024 * 1024)} MB; máximo {MAX_MEDIA_BYTES // (1024 * 1024)} MB")
    kind = "video" if mime.startswith("video/") else "image"
    path = f"assets/{uuid.uuid4().hex}.{ALLOWED_MEDIA[mime]}"
    url = services.storage.upload(data, path, mime)
    ai_description = ""
    if len(data) <= MAX_DESCRIBE_BYTES:
        try:
            ai_description = services.llm.describe_media(data, mime)
        except Exception:
            log.exception("No se pudo describir el material %s", path)
    return services.repo.add_asset(AssetRec(
        kind=kind, mime=mime, url=url, path=path, source=source,
        user_description=user_description.strip()[:1000], ai_description=ai_description[:2000],
    ))
