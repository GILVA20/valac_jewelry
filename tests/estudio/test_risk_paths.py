"""Cobertura dirigida por riesgo: rutas de error y caminos poco frecuentes que sí ocurren en producción."""
from __future__ import annotations

import io
import re
from datetime import date
from types import SimpleNamespace

import pytest

from valac_estudio import cli, commands, images, pipeline
from valac_estudio.config import Config, ConfigError
from valac_estudio.llm import FakeProvider, GeminiProvider, LLMError
from valac_estudio.services import build_services

from .conftest import TODAY, make_env
from .test_web import _login, app, client  # noqa: F401 - fixtures reutilizadas

DAY = date(2026, 12, 11)


def _texts(services):
    return [m["text"]["body"] for m in services.wa.sent if m["type"] == "text"]


# ------------------------------------------------------------------ panel


@pytest.mark.integration
def test_panel_correct_material_media_and_errors(client, services):  # noqa: F811
    token = _login(client)
    pipeline.generate(services, DAY)
    images.render_package(services, DAY)

    response = client.post("/admin/contenido/p/2026-12-11/corrige", data={"csrf_token": token, "number": "2",
                                                                          "text": "los dedos"})
    assert response.status_code == 302
    assert services.repo.get_package(DAY).data["images"][1]["corrections"] == ["los dedos"]
    client.post("/admin/contenido/p/2026-12-11/corrige", data={"csrf_token": token, "number": "", "text": ""})
    assert "Escribe qué corregir" in client.get("/admin/contenido/p/2026-12-11").get_data(as_text=True)

    ok = client.post("/admin/contenido/material", data={"csrf_token": token, "description": "Aurea con permiso",
                                                        "file": (io.BytesIO(b"\xff\xd8jpeg"), "a.jpg", "image/jpeg")},
                     content_type="multipart/form-data", follow_redirects=True)
    assert "Material #" in ok.get_data(as_text=True) and len(services.repo.assets) == 1
    bad = client.post("/admin/contenido/material", data={"csrf_token": token,
                                                         "file": (io.BytesIO(b"%PDF"), "a.pdf", "application/pdf")},
                      content_type="multipart/form-data", follow_redirects=True)
    assert "Tipo de archivo no permitido" in bad.get_data(as_text=True)
    empty = client.post("/admin/contenido/material", data={"csrf_token": token}, follow_redirects=True)
    assert "Elige un archivo" in empty.get_data(as_text=True)

    url = services.repo.get_package(DAY).data["images"][0]["url"]
    path = url.split("/admin/contenido/media/", 1)[1]
    assert client.get(f"/admin/contenido/media/{path}").data.startswith(b"\x89PNG")
    assert client.get("/admin/contenido/media/estudio/nada.png").status_code == 404
    assert client.get("/admin/contenido/media/..%2F..%2Fsecret").status_code == 404

    assert client.get("/admin/contenido/p/2026-13-40").status_code == 400
    assert client.get("/admin/contenido/job/no-existe").status_code == 404
    hist = client.get("/admin/contenido/historial").get_data(as_text=True)
    assert "Momento" in hist and "TALLA" in hist
    assert client.get("/admin/contenido/").headers["Location"].endswith("/admin/contenido/p/2026-12-10")


@pytest.mark.integration
def test_panel_shows_empty_day_with_run_button(client):  # noqa: F811
    _login(client)
    html = client.get("/admin/contenido/p/2026-12-20").get_data(as_text=True)
    assert "No hay paquete para este día" in html and "Ejecutar ahora" in html


# ------------------------------------------------------------------ comandos


@pytest.mark.unit
def test_whatsapp_correct_command_and_real_photo_refusal(services):
    pipeline.generate(services, TODAY)
    images.render_package(services, TODAY)
    commands.handle(services, "Corrige 3: menos brillo")
    assert services.wa.sent[-1]["image"]["caption"].startswith("3. Story 2 corregida")
    commands.handle(services, "Corrige 9: nada")
    assert _texts(services)[-1] == "El paquete tiene 4 imágenes; no existe la 9"


@pytest.mark.unit
def test_commands_without_data_answer_helpfully(services):
    commands.handle(services, "VER")
    commands.handle(services, "Corrige 1: x")
    commands.handle(services, "Revisión semanal")
    commands.handle(services, "Resultados: muy bien")
    commands.handle(services, "Caption para:")
    commands.handle(services, "Ruta del mes: corta")
    commands.handle(services, "hola")
    assert _texts(services) == [
        "Aún no hay paquetes. Escribe 'Paquete de hoy'.",
        "No hay paquete para corregir. Escribe 'Paquete de hoy'.",
        "No hay paquetes en los últimos 7 días para revisar.",
        "No encontré números. Formato: Resultados: vistas 1200, DMs 3, citas 1, nota: ...",
        "Falta el texto después de los dos puntos. Escribe 'Ayuda' para ver ejemplos.",
        "La ruta es muy corta. Pega la ruta completa después de 'Ruta del mes:'.",
        "No entendí. Escribe 'Ayuda' para ver los comandos.",
    ]


@pytest.mark.unit
def test_appointment_prep_is_internal_and_not_linted(services, fake):
    fake.generate_text = lambda system, user: "Fase 4: pregunta el presupuesto y el precio objetivo."
    commands.handle(services, "Prepara mi cita con: Andrés")
    assert _texts(services) == ["Preparación de tu cita", "Fase 4: pregunta el presupuesto y el precio objetivo."]


@pytest.mark.unit
def test_copy_that_stays_dirty_is_sent_with_warning(services, fake):
    fake.generate_text = lambda system, user: "Descubre el precio!"
    commands.handle(services, "Caption para: algo")
    texts = _texts(services)
    assert texts[0].startswith("⚠ Revisa antes de usar:") and texts[-1] == "Descubre el precio!"


@pytest.mark.unit
def test_media_without_prefix_and_rejected_type(services, monkeypatch):
    assert commands.handle_media(services, "1", "image/jpeg", "foto") == "media sin 'Material:'"
    monkeypatch.setattr(services.wa, "download_media", lambda mid: (b"%PDF", "application/pdf"))
    commands.handle_media(services, "1", "application/pdf", "Material: factura")
    assert _texts(services)[-1].startswith("Tipo de archivo no permitido")


@pytest.mark.unit
def test_route_reset_and_dm_times(services):
    services.repo.set_setting("ruta_mes", "x" * 50)
    commands.handle(services, "Ruta del mes: default")
    assert services.repo.get_setting("ruta_mes") is None


@pytest.mark.unit
@pytest.mark.parametrize("raw, expected", [("1,200", 1200), ("2.5k", 2500), ("1.300", 1300), ("15", 15), ("3k", 3000)])
def test_number_parsing(raw, expected):
    assert commands._number(raw) == expected


# ------------------------------------------------------------------ pipeline


def _good_package():
    return FakeProvider().generate_json("", "", "package")


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda p: p["post"].pop("caption"), "Falta post.caption"),
        (lambda p: p["stories"].pop(), "exactamente 3 stories"),
        (lambda p: p.pop("dm_reply"), "Falta dm_reply"),
        (lambda p: p["briefs"].pop(), "Faltan briefs: story3"),
        (lambda p: p["briefs"][1].update(source="tiktok"), "source inválido"),
        (lambda p: p["briefs"][1].update(brief_en=""), "alternativa en imagen obligatoria"),
        (lambda p: p["briefs"][0].update(source="screen_recording"), "material del ganador"),
    ],
)
def test_validate_package_errors(mutate, expected):
    pkg = _good_package()
    mutate(pkg)
    errors, _ = pipeline.validate_package(pkg, {"material": {"type": "ai"}})
    assert any(expected in e for e in errors), errors


@pytest.mark.unit
def test_validate_package_warns_on_short_brief_and_reorders_slots():
    pkg = _good_package()
    pkg["briefs"].reverse()
    pkg["briefs"][0]["brief_en"] = "short brief"
    errors, warnings = pipeline.validate_package(pkg, {"material": {"type": "ai"}})
    assert errors == [] and [b["slot"] for b in pkg["briefs"]] == ["feed", "story1", "story2", "story3"]
    assert any("story3 con 2 palabras" in w for w in warnings)


@pytest.mark.unit
def test_hard_rule_violation_aborts_instead_of_delivering(services):
    class AlwaysSocialProof(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            data = super().generate_json(system, user, schema_hint)
            if schema_hint == "curation":
                data["winner"].update(pillar="prueba_social", material={"type": "ai"})
            return data

    services.llm = AlwaysSocialProof()
    with pytest.raises(pipeline.PipelineError, match="no negociables"):
        pipeline.generate(services, DAY)
    assert services.repo.get_package(DAY) is None


@pytest.mark.unit
def test_incomplete_package_is_retried_once_then_fails(services):
    class Incomplete(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            data = super().generate_json(system, user, schema_hint)
            if schema_hint == "package":
                data["post"].pop("caption")
            return data

    services.llm = Incomplete()
    with pytest.raises(pipeline.PipelineError, match="incompleto"):
        pipeline.generate(services, DAY)
    assert [c[1] for c in services.llm.calls if c[0] == "json"] == ["curation", "package", "package"]


@pytest.mark.unit
def test_soft_rule_violation_is_delivered_with_visible_warning(services):
    class StaleFormat(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            data = super().generate_json(system, user, schema_hint)
            if schema_hint == "curation":
                data["winner"]["final_score"] = 80
            return data

    services.llm = StaleFormat()
    package = pipeline.generate(services, DAY)
    assert any("Puntaje final 80" in w for w in package.warnings)


# ------------------------------------------------------------------ Gemini (cliente simulado)


class _Models:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _gemini(responses):
    models = _Models(responses)
    cfg = SimpleNamespace(text_model="t", vision_model="v", image_model="i", gemini_api_key="k")
    return GeminiProvider(cfg, client=SimpleNamespace(models=models), sleep=lambda s: None), models


@pytest.mark.unit
def test_gemini_check_describe_and_empty_answers():
    provider, models = _gemini([SimpleNamespace(text='{"pass": false, "failed_points": [1], "fix_instruction": 2}')])
    assert provider.check_image(b"\x89PNG", "list") == {"pass": False, "failed_points": ["1"], "fix_instruction": "2"}
    assert models.calls[0]["model"] == "v" and models.calls[0]["contents"][0].inline_data.mime_type == "image/png"
    provider, _ = _gemini([SimpleNamespace(text=" Mano izquierda ")])
    assert provider.describe_media(b"\xff\xd8", "image/jpeg") == "Mano izquierda"
    provider, _ = _gemini([SimpleNamespace(text="")])
    with pytest.raises(LLMError, match="vacío"):
        provider.generate_text("s", "u")
    provider, _ = _gemini([SimpleNamespace(text="no-json")])
    with pytest.raises(LLMError, match="ilegible"):
        provider.check_image(b"x", "c")
    provider, _ = _gemini([SimpleNamespace(candidates=[])])
    with pytest.raises(LLMError, match="no devolvió imagen"):
        provider.generate_image("p", "9:16")


@pytest.mark.unit
def test_gemini_non_quota_errors_are_not_retried():
    provider, models = _gemini([ValueError("400 INVALID_ARGUMENT")])
    with pytest.raises(ValueError):
        provider.generate_text("s", "u")
    assert len(models.calls) == 1


@pytest.mark.unit
def test_gemini_requires_api_key():
    cfg = SimpleNamespace(text_model="t", vision_model="v", image_model="i", gemini_api_key="")
    with pytest.raises(ConfigError, match="GOOGLE_GENAI_API_KEY"):
        GeminiProvider(cfg)


class _GenaiClientError(Exception):
    """Forma de google.genai.errors.ClientError: code + mensaje con el JSON de Google."""

    def __init__(self, code, message):
        super().__init__(f"{code} RESOURCE_EXHAUSTED. {{'error': {{'code': {code}, 'message': '{message}'}}}}")
        self.code = code


@pytest.mark.unit
def test_gemini_without_credits_fails_fast_with_actionable_message():
    """Regresión de la prueba real del 10 dic: 402 'prepayment credits are depleted' no es un 429 pasajero."""
    from valac_estudio.llm import BillingError

    provider, models = _gemini([_GenaiClientError(402, "Your prepayment credits are depleted.")])
    with pytest.raises(BillingError, match="Recarga en Google AI Studio"):
        provider.generate_json("s", "u", "weekly")
    assert len(models.calls) == 1  # sin reintentos ni esperas


@pytest.mark.unit
def test_rate_limit_429_is_still_retried():
    provider, models = _gemini([_GenaiClientError(429, "Resource has been exhausted (e.g. check quota)."),
                                SimpleNamespace(text='{"ok": 1}')])
    assert provider.generate_json("s", "u", "weekly") == {"ok": 1} and len(models.calls) == 2


# ------------------------------------------------------------------ servicios y CLI


@pytest.mark.unit
def test_build_services_production_uses_one_client_per_schema(tmp_path, monkeypatch):
    from valac_estudio.catalog import SupabaseCatalog
    from valac_estudio.repo import SupabaseRepo

    from .fakes import FakeSupabase

    base = FakeSupabase()
    base.seed("products", [{"id": 1, "nombre": "Solitario Aurea", "imagen": "https://cdn/a.webp", "destacado": True}])
    created = []

    def fake_client(url, key, schema):
        created.append((url, key, schema))
        return base.view(schema)

    monkeypatch.setattr("valac_estudio.services._client", fake_client)
    cfg = Config.from_env(make_env(tmp_path, ESTUDIO_DEMO="0", SUPABASE_URL="https://p.supabase.co",
                                   SUPABASE_SERVICE_ROLE_KEY="srk", WHATSAPP_MODE="simulado"))
    services = build_services(cfg, llm=FakeProvider())
    assert created == [("https://p.supabase.co", "srk", "estudio"), ("https://p.supabase.co", "srk", "public")]
    assert isinstance(services.repo, SupabaseRepo) and isinstance(services.catalog, SupabaseCatalog)
    assert type(services.wa.transport).__name__ == "SimulatedTransport"
    # Uso intercalado (como pasa en el web con hilos): ninguno le cambia el schema al otro.
    services.repo.set_setting("k", "v")
    assert [p.nombre for p in services.catalog.products()] == ["Solitario Aurea"]
    assert services.repo.get_setting("k") == "v"
    with pytest.raises(ConfigError, match="SUPABASE_SERVICE_ROLE_KEY"):
        build_services(Config.from_env(make_env(tmp_path, ESTUDIO_DEMO="0")), llm=FakeProvider())


@pytest.mark.unit
def test_service_clients_are_cached_per_schema_and_per_thread(monkeypatch):
    import threading

    from valac_estudio import services as svc

    svc._client.cache_clear()
    made = []

    class Real:
        def __init__(self, schema):
            self.schema_name = schema

        def table(self, name):
            return SimpleNamespace(execute=lambda: (self.schema_name, threading.get_ident(), id(self)))

    monkeypatch.setattr("supabase.create_client",
                        lambda url, key, options=None: made.append(options.schema) or Real(options.schema))
    a = svc._client("https://p.supabase.co", "k", "estudio")
    assert svc._client("https://p.supabase.co", "k", "estudio") is a
    assert svc._client("https://p.supabase.co", "k", "public") is not a
    assert made == []  # se crean al primer uso, no al arrancar
    first = a.table("jobs").execute()
    assert a.table("jobs").execute() == first and made == ["estudio"]
    other = []
    worker = threading.Thread(target=lambda: other.append(a.table("jobs").execute()))
    worker.start()
    worker.join()
    assert other[0][0] == "estudio" and other[0][2] != first[2]  # el hilo de fondo tiene su propio cliente
    assert made == ["estudio", "estudio"]
    svc._client.cache_clear()


@pytest.mark.unit
def test_dropped_connection_is_retried_but_real_errors_are_not():
    import httpx

    from valac_estudio.supabase_safe import RETRIES, ThreadLocalClient

    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.RemoteProtocolError("Server disconnected")
        return "ok"

    builder = SimpleNamespace(eq=lambda *a: builder, execute=flaky)
    supa = ThreadLocalClient(lambda: SimpleNamespace(table=lambda name: builder))
    assert supa.table("jobs").eq("id", 1).execute() == "ok" and calls["n"] == 2

    always = SimpleNamespace(execute=lambda: (_ for _ in ()).throw(httpx.RemoteProtocolError("down")))
    supa = ThreadLocalClient(lambda: SimpleNamespace(table=lambda name: always))
    with pytest.raises(httpx.RemoteProtocolError):
        supa.table("jobs").execute()

    count = {"n": 0}

    def bad():
        count["n"] += 1
        raise ValueError("permission denied")

    supa = ThreadLocalClient(lambda: SimpleNamespace(table=lambda name: SimpleNamespace(execute=bad)))
    with pytest.raises(ValueError):
        supa.table("jobs").execute()
    assert count["n"] == 1 and RETRIES >= 1


@pytest.mark.unit
def test_dedupe_ignores_jobs_killed_by_a_dyno_restart(services):
    from datetime import timedelta

    from valac_estudio.repo import utcnow

    stuck = services.repo.create_job("daily", {"date": "2026-12-11"})
    services.repo.update_job(stuck.id, status="running")
    services.jobs.sync = True
    assert services.jobs.submit("daily", lambda: "ok", {"date": "2026-12-11"}, dedupe=True) == stuck.id  # aún vivo
    services.repo.jobs[stuck.id].created_at = utcnow() - timedelta(minutes=31)
    new_id = services.jobs.submit("daily", lambda: "ok", {"date": "2026-12-11"}, dedupe=True)
    assert new_id != stuck.id and services.repo.get_job(new_id).status == "done"


@pytest.mark.unit
def test_cli_daily_failure_notifies_and_returns_1(tmp_path, monkeypatch, capsys):
    from valac_estudio.llm import QuotaError

    class NoQuota(FakeProvider):
        def generate_json(self, *a, **k):
            raise QuotaError("Gemini sin cuota")

    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    for key, value in make_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("valac_estudio.services.build_provider", lambda cfg: NoQuota())
    assert cli.main(["daily", "--date", "2026-12-11", "--dry-run"]) == 1
    assert re.search(r"Falló el paquete del 2026-12-11: QuotaError", capsys.readouterr().out)


# ------------------------------------------------------------------ progreso en vivo


@pytest.mark.unit
def test_failed_job_marks_the_running_step_as_error(services):
    from valac_estudio import progress

    progress.step("suelto", "Fuera de un trabajo")  # CLI/pruebas: no hace nada
    services.jobs.sync = True

    def boom():
        progress.step("contexto", "Leyendo catálogo")
        progress.done("contexto", "40 piezas")
        progress.step("curaduria", "Curaduría", "la IA está pensando")
        raise RuntimeError("Claude no respondió")

    job = services.repo.get_job(services.jobs.submit("daily", boom, {"date": "2026-12-11"}))
    assert job.status == "error"
    assert [(s["key"], s["status"], s["detail"]) for s in job.progress] == [
        ("contexto", "done", "40 piezas"), ("curaduria", "error", "Claude no respondió")]

    job = services.repo.get_job(services.jobs.submit("daily", lambda: 1 / 0, {"date": "2026-12-12"}))
    assert [(s["key"], s["status"]) for s in job.progress] == [("error", "error")]  # falló antes del primer paso
    assert progress.current() is None


@pytest.mark.unit
def test_progress_without_migration_013_still_shows_current_step():
    from valac_estudio import progress
    from valac_estudio.jobs import JobRunner
    from valac_estudio.repo import SupabaseRepo

    from .fakes import FakeSupabase, parse_migration_without

    repo = SupabaseRepo(FakeSupabase(parse_migration_without("013_estudio_progreso.sql")).view("estudio"))
    seen = []

    def work():
        progress.step("curaduria", "Curaduría", "la IA está pensando")
        seen.append(repo.get_job(job_id).message)
        return "ok"

    runner = JobRunner(repo, sync=True)
    job_id = repo.create_job("daily", {}).id
    runner._run(job_id, "daily", work)
    assert seen == ["Curaduría · la IA está pensando"]
    job = repo.get_job(job_id)
    assert job.status == "done" and job.progress == []


@pytest.mark.unit
def test_latest_job_for_a_day_skips_other_days_and_dead_jobs(services, monkeypatch):
    from datetime import timedelta

    from valac_estudio.repo import utcnow

    services.jobs.sync = True
    first = services.jobs.submit("daily", lambda: "ok", {"date": "2026-12-11", "force": False})
    other = services.jobs.submit("daily", lambda: "ok", {"date": "2026-12-12", "force": False})
    again = services.jobs.submit("daily", lambda: "ok", {"date": "2026-12-11", "force": True})
    services.repo.jobs[first].created_at -= timedelta(seconds=5)
    assert services.jobs.latest_for("daily", {"date": "2026-12-11"}).id == again
    assert services.jobs.latest_for("daily", {"date": "2026-12-12"}).id == other
    assert services.jobs.latest_for("daily", {"date": "2026-12-13"}) is None
    services.repo.update_job(other, status="running")
    later = utcnow() + timedelta(minutes=31)
    monkeypatch.setattr("valac_estudio.jobs.utcnow", lambda: later)
    assert services.jobs.latest_for("daily", {"date": "2026-12-12"}) is None  # murió con un reinicio del dyno


# ------------------------------------------------------------------ piezas pedidas desde el Catálogo


@pytest.mark.unit
def test_preferred_piece_reaches_curation_even_outside_the_first_40_and_is_used_once(services):
    from valac_estudio.catalog import MAX_PRODUCTS, Product, StaticCatalog

    pieces = [Product(id=i, nombre=f"Pieza {i}", images=(f"https://cdn.test/products/{i}.webp",))
              for i in range(1, MAX_PRODUCTS + 6)]
    services.catalog = StaticCatalog(pieces)
    pipeline.set_preferred_products(services.repo, [MAX_PRODUCTS + 5])
    ctx = pipeline.build_context(services, services.knowledge(), DAY)
    assert ctx["piezas_pedidas_por_gil"] == [{"product_id": MAX_PRODUCTS + 5, "nombre": f"Pieza {MAX_PRODUCTS + 5}"}]
    assert any(p["product_id"] == MAX_PRODUCTS + 5 for p in ctx["catalogo"])
    pipeline.generate(services, DAY)
    assert pipeline.preferred_products(services.repo) == []


@pytest.mark.unit
def test_corrupt_preferred_setting_is_ignored(services):
    services.repo.set_setting(pipeline.PREFERRED_KEY, "no es json")
    assert pipeline.preferred_products(services.repo) == []
    services.repo.set_setting(pipeline.PREFERRED_KEY, '[3, "4", "x"]')
    assert pipeline.preferred_products(services.repo) == [3, 4]


# ------------------------------------------------------------------ imágenes de paquetes viejos


@pytest.mark.unit
def test_old_packages_with_cdn_image_urls_render_with_supabase_urls(services, tmp_path):
    import dataclasses

    from valac_estudio.blocks import package_blocks

    pipeline.generate(services, DAY)
    images.render_package(services, DAY)
    package = services.repo.get_package(DAY)
    data = dict(package.data)
    data["images"] = [dict(img, url=f"https://cdn.valac/products/estudio/packages/2026-12-11/{img['slot']}-v1.jpg")
                      if img.get("url") else img for img in data["images"]]
    cfg = Config.from_env(make_env(tmp_path, ESTUDIO_DEMO="0", SUPABASE_URL="https://p.supabase.co",
                                   SUPABASE_SERVICE_ROLE_KEY="srk", CDN_BASE_URL="https://cdn.valac/products/"))
    urls = [b.url for b in package_blocks(dataclasses.replace(package, data=data), cfg) if b.kind == "image"]
    assert urls and all(
        u.startswith("https://p.supabase.co/storage/v1/object/public/CatalogoJoyasValacJoyas/estudio/packages/")
        for u in urls)
