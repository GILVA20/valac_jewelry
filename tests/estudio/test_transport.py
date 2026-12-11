from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from valac_estudio import whatsapp
from valac_estudio.config import Config, ConfigError
from valac_estudio.repo import MemoryRepo, PackageRec
from valac_estudio.whatsapp import (
    CloudTransport,
    DryRunTransport,
    SimulatedTransport,
    WhatsApp,
    WhatsAppError,
    build_transport,
)

from .conftest import make_env
from .fakes import FakeHTTP

pytestmark = pytest.mark.contract


def _cfg(tmp_path, **env) -> Config:
    base = {"WHATSAPP_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "1234", "WHATSAPP_DRY_RUN": ""}
    return Config.from_env(make_env(tmp_path, **{**base, **env}))


@pytest.mark.parametrize(
    "mode, dry, expected",
    [("", "", "cloud"), ("", "1", "dry_run"), ("simulado", "", "simulado"), ("SIMULADO", "1", "simulado"),
     ("cloud", "1", "cloud"), ("dry_run", "", "dry_run")],
)
def test_whatsapp_mode_resolution(tmp_path, mode, dry, expected):
    assert _cfg(tmp_path, WHATSAPP_MODE=mode, WHATSAPP_DRY_RUN=dry).whatsapp_mode == expected


def test_invalid_mode_fails_fast(tmp_path):
    with pytest.raises(ConfigError):
        _cfg(tmp_path, WHATSAPP_MODE="baileys")


def test_cloud_credentials_only_required_in_cloud_mode(tmp_path):
    empty = {"WHATSAPP_TOKEN": "", "WHATSAPP_PHONE_NUMBER_ID": "", "ESTUDIO_LLM_PROVIDER": "fake"}
    assert "WHATSAPP_TOKEN" in _cfg(tmp_path, WHATSAPP_MODE="cloud", **empty).missing_for_production()
    assert _cfg(tmp_path, WHATSAPP_MODE="simulado", **empty).missing_for_production() == []


def test_build_transport_by_mode(tmp_path):
    repo, http = MemoryRepo(), FakeHTTP()
    assert isinstance(build_transport(_cfg(tmp_path, WHATSAPP_MODE="cloud"), repo, http), CloudTransport)
    assert isinstance(build_transport(_cfg(tmp_path, WHATSAPP_MODE="dry_run"), repo, http), DryRunTransport)
    assert isinstance(build_transport(_cfg(tmp_path, WHATSAPP_MODE="simulado"), repo, http), SimulatedTransport)


def test_cloud_transport_posts_graph_payload(tmp_path):
    cfg, http = _cfg(tmp_path, WHATSAPP_MODE="cloud"), FakeHTTP()
    wa = WhatsApp(cfg, http=http, transport=CloudTransport(cfg, http))
    wa.send_text("Hola")
    wa.send_image("https://cdn/a.png", "1. Feed")
    wa.send_template("valac_paquete_listo", "es_MX", ["11 de diciembre"])
    call = http.calls[0]
    assert call["url"] == "https://graph.facebook.com/v21.0/1234/messages"
    assert call["headers"]["Authorization"] == "Bearer tok"
    assert http.graph_messages[0] == {"messaging_product": "whatsapp", "to": "528112345678", "type": "text",
                                      "text": {"body": "Hola", "preview_url": False}}
    assert http.graph_messages[1]["image"] == {"link": "https://cdn/a.png", "caption": "1. Feed"}
    assert http.graph_messages[2]["template"]["components"][0]["parameters"] == [{"type": "text", "text": "11 de diciembre"}]


def test_cloud_transport_reports_meta_errors_without_leaking_token(tmp_path):
    cfg, http = _cfg(tmp_path, WHATSAPP_MODE="cloud"), FakeHTTP()
    http.graph_error = (400, {"error": {"code": 131047, "message": "Re-engagement message"}})
    wa = WhatsApp(cfg, http=http, transport=CloudTransport(cfg, http))
    with pytest.raises(WhatsAppError, match="131047 Re-engagement") as info:
        wa.send_text("hola")
    assert "tok" not in str(info.value)


def test_cloud_transport_requires_credentials(tmp_path):
    cfg = _cfg(tmp_path, WHATSAPP_MODE="cloud", WHATSAPP_TOKEN="")
    with pytest.raises(WhatsAppError, match="Faltan"):
        WhatsApp(cfg, http=FakeHTTP(), transport=CloudTransport(cfg, FakeHTTP())).send_text("x")


def test_long_text_is_split_into_several_messages(tmp_path):
    cfg, repo = _cfg(tmp_path, WHATSAPP_MODE="simulado"), MemoryRepo()
    wa = WhatsApp(cfg, transport=SimulatedTransport(repo))
    wa.send_text("\n\n".join(["p" * 3000] * 3))
    assert len(repo.outbox) == 3 and all(len(m["payload"]["text"]["body"]) <= 4000 for m in repo.outbox)


def test_dry_run_prints(tmp_path, capsys):
    WhatsApp(_cfg(tmp_path, WHATSAPP_MODE="dry_run")).send_text("Hola Gil")
    assert "[WhatsApp dry-run] TEXTO\nHola Gil" in capsys.readouterr().out


def test_download_media_flow_and_validation(tmp_path):
    cfg, http = _cfg(tmp_path, WHATSAPP_MODE="cloud"), FakeHTTP()
    http.media["555"] = (b"\xff\xd8foto", "image/jpeg")
    wa = WhatsApp(cfg, http=http)
    assert wa.download_media("555") == (b"\xff\xd8foto", "image/jpeg")
    assert all(c["headers"]["Authorization"] == "Bearer tok" for c in http.calls)
    with pytest.raises(WhatsAppError, match="inválido"):
        wa.download_media("../me")
    with pytest.raises(WhatsAppError, match="No pude leer"):
        wa.download_media("404")


class _Svc:
    def __init__(self, cfg, transport):
        self.cfg, self.repo = cfg, MemoryRepo()
        self.wa = WhatsApp(cfg, transport=transport(self.repo) if transport is SimulatedTransport else transport())


@pytest.mark.parametrize(
    "mode, transport, inbound_hours_ago, expected",
    [
        ("simulado", SimulatedTransport, None, "sent"),  # canal sin ventana de 24 h: siempre directo
        ("dry_run", DryRunTransport, None, "template"),  # se comporta como Cloud
        ("dry_run", DryRunTransport, 23, "sent"),
        ("dry_run", DryRunTransport, 25, "template"),
    ],
)
def test_deliver_decision_matrix(tmp_path, mode, transport, inbound_hours_ago, expected):
    svc = _Svc(_cfg(tmp_path, WHATSAPP_MODE=mode), transport)
    if inbound_hours_ago is not None:
        whatsapp.mark_inbound(svc.repo, datetime.now(UTC) - timedelta(hours=inbound_hours_ago))
    package = svc.repo.save_package(PackageRec(date=date(2026, 12, 11), score=91, keyword="TALLA", data={}))
    assert whatsapp.deliver(svc, package) == expected
    stored = svc.repo.get_package(package.date)
    assert stored.status == ("delivered" if expected == "sent" else "ready")
    assert (svc.repo.get_setting(whatsapp.PENDING_KEY) == "2026-12-11") == (expected == "template")
