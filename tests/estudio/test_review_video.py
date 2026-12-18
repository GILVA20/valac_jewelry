"""Criterio de Gil: Gemini revisa a Claude como marketero, nada se ve IA, y los videos son un prompt manual."""
from __future__ import annotations

from datetime import date

import pytest

from valac_estudio import images, pipeline
from valac_estudio.blocks import package_blocks
from valac_estudio.knowledge import KnowledgeError, image_check_additions
from valac_estudio.llm import NEON_CAPTION, NEON_SEASONAL_CAPTIONS, FakeProvider, HybridProvider
from valac_estudio.whatsapp import GEMINI_CHAT_URL, render_package_email

pytestmark = pytest.mark.unit

DAY = date(2026, 12, 11)


def _with(services, **kwargs):
    services.llm = FakeProvider(**kwargs)
    return services.llm


def test_neon_approves_and_claude_copy_stays(services, monkeypatch):
    llm = _with(services, review="approve")
    systems = []
    original = llm.review_json
    monkeypatch.setattr(llm, "review_json", lambda system, user: systems.append(system) or original(system, user))
    package = pipeline.generate(services, DAY)
    assert "GIL'S REVIEW CRITERIA" in systems[0] and "MANUAL DE COPY" in systems[0]  # Neon juzga con tu criterio
    review = package.data["review"]
    assert review["passed"] and review["changed"] == [] and review["model"] == "fake-neon"
    assert package.data["package"]["post"]["caption"] != NEON_CAPTION
    block = next(b for b in package_blocks(package, services.cfg) if b.meta.get("review"))
    assert block.label == "Revisión de marketing · Gemini (fake-neon)" and "Aprobó" in block.text
    assert "Venta 8" in block.text


def test_neon_rejects_and_its_rewrites_are_applied_before_the_images(services):
    llm = _with(services, review="reject", fail_first_checks=0)
    package = pipeline.generate(services, DAY)
    data = package.data
    review = data["review"]
    assert not review["passed"] and review["scores"]["venta"] == 5
    assert data["package"]["post"]["caption"] == NEON_SEASONAL_CAPTIONS["diciembre"]  # DAY es diciembre: Neon reescribe con CTA
    assert data["package"]["stories"][2]["text"].startswith("Escribe TALLA. Lo resolvemos")
    assert "campo.inventado" not in review["changed"]  # solo rutas de textos que existen
    assert review["before"]["post.caption"] != NEON_SEASONAL_CAPTIONS["diciembre"]  # se guarda lo que escribió Claude
    ai_slots = [b["slot"] for b in data["package"]["briefs"] if b["source"] == "ai"]
    assert {f"brief.{s}" for s in ai_slots} <= set(review["changed"])

    prompts_sent = []
    original = llm.generate_image
    llm.generate_image = lambda prompt, ar: prompts_sent.append(prompt) or original(prompt, ar)
    images.render_package(services, DAY)
    assert prompts_sent and all("Candid, unposed" in p for p in prompts_sent)
    text = next(b for b in package_blocks(services.repo.get_package(DAY), services.cfg) if b.meta.get("review")).text
    assert "Corrigió: caption, story 3, prompt de imagen" in text and "render" in text


def test_neon_rewrite_that_breaks_copy_rules_is_not_applied(services, monkeypatch):
    llm = _with(services)
    monkeypatch.setattr(llm, "review_json", lambda system, user: {
        "scores": {"realismo": 9, "emocion": 9, "venta": 6, "biblia": 9}, "notes": "más venta",
        "fields": {"post.caption": "¡Aprovecha la oferta de diciembre!\nCita privada — link en perfil.",
                   "dm_reply": "Gracias por escribir. Lo vemos en una cita privada de 45 minutos esta semana."},
        "briefs": {"story1": "muy corto"}})
    package = pipeline.generate(services, DAY)
    review = package.data["review"]
    assert package.data["package"]["post"]["caption"] != review["before"].get("post.caption", "x")
    assert "¡" not in package.data["package"]["post"]["caption"]
    assert review["changed"] == ["dm_reply"]
    assert any(r.startswith("post.caption") for r in review["rejected"])
    assert any(r.startswith("brief story1: llegó recortado") for r in review["rejected"])
    assert any(w.startswith("Gemini no aplicó post.caption") for w in package.warnings)


def test_neon_failure_keeps_claude_version_with_a_visible_warning(services):
    _with(services, review="fail")
    package = pipeline.generate(services, DAY)
    assert package.status == "ready" and package.data["review"] is None
    assert any("revisión de marketing de Gemini falló" in w for w in package.warnings)
    assert not any(b.meta.get("review") for b in package_blocks(package, services.cfg))


def test_missing_scores_never_count_as_approved():
    summary = pipeline.apply_review({"briefs": []}, {"scores": {"realismo": 10, "emocion": "9"}}, linter=None)
    assert summary["scores"] == {"realismo": 10, "emocion": 9, "venta": 0, "biblia": 0} and not summary["passed"]


def test_claude_writes_and_gemini_reviews_in_hybrid():
    text, visual = FakeProvider(review="fail"), FakeProvider(review="approve")
    hybrid = HybridProvider(text=text, visual=visual, fallback=visual)
    assert hybrid.review_json("s", "u")["scores"]["venta"] == 8
    assert ("review", "") in visual.calls and ("review", "") not in text.calls
    assert hybrid.reviewer_model == "fake-neon"


# ------------------------------------------------------------------ videos


def test_video_idea_is_never_generated_and_gets_a_1200_word_prompt(services):
    llm = _with(services, video_slot="story2", fail_first_checks=0)
    package = pipeline.generate(services, DAY)
    video = next(b for b in package.data["package"]["briefs"] if b["slot"] == "story2")
    assert video["source"] == "video_manual" and video["brief_en"] is None
    assert len(video["video_prompt_en"].split()) >= 1200
    assert any(c[0] == "text" and c[1].startswith("Write the video prompt for the story2") for c in llm.calls)

    result = images.render_package(services, DAY)
    assert sum(1 for c in llm.calls if c[0] == "image") == 3  # feed, story1 y story3; el video no
    entry = next(i for i in result if i["slot"] == "story2")
    assert entry["url"] is None and entry["warning"] is None and entry["video_prompt_en"] == video["video_prompt_en"]
    assert images.render_package(services, DAY) and sum(1 for c in llm.calls if c[0] == "image") == 3  # reanudar no lo genera

    package = services.repo.get_package(DAY)
    blocks = package_blocks(package, services.cfg)
    block = next(b for b in blocks if b.meta.get("gemini"))
    assert block.kind == "copy" and "3. Story 2 · video: pega este prompt en Gemini chat" in block.label
    assert "palabras, no se genera" in block.label and block.text == video["video_prompt_en"]
    assert GEMINI_CHAT_URL in render_package_email(package, blocks, services.cfg)


def test_short_video_prompt_is_expanded_once(services):
    llm = _with(services, video_slot="story2", short_video_first=True)
    package = pipeline.generate(services, DAY)
    video = next(b for b in package.data["package"]["briefs"] if b["slot"] == "story2")
    assert len(video["video_prompt_en"].split()) >= 1200
    assert sum(1 for c in llm.calls if c[1].startswith("Write the video prompt")) == 2
    assert not any("prompt de video" in w for w in package.warnings)


def test_video_prompt_that_stays_short_is_flagged(services, monkeypatch):
    llm = _with(services, video_slot="story2")
    monkeypatch.setattr(llm, "generate_text", lambda system, user: "Slow push-in on his hand.")
    package = pipeline.generate(services, DAY)
    assert any("prompt de video de story2 quedó de 5 palabras" in w for w in package.warnings)


# ------------------------------------------------------------------ autochequeo de imagen


def test_image_check_includes_not_ai_and_emotion_points(services):
    seen = []
    llm = _with(services, fail_first_checks=0)
    original = llm.check_image
    llm.check_image = lambda image, checklist: seen.append(checklist) or original(image, checklist)
    pipeline.generate(services, DAY)
    images.render_package(services, DAY)
    assert seen and all("(11) it looks like a real photograph, not AI" in c and "(12) the emotion" in c for c in seen)
    assert all("(10) it looks like a film still" in c for c in seen)


def test_criteria_file_without_check_points_fails_loudly():
    with pytest.raises(KnowledgeError, match="IMAGE CHECK ADDITIONS"):
        image_check_additions("GIL'S REVIEW CRITERIA\n1. DOES IT LOOK AI?\n")
