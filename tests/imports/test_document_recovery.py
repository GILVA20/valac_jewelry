from __future__ import annotations

import base64
import json
from datetime import date, datetime, timezone

import pytest

from valac_imports.documents.intake import DocumentService, static_ine_path
from valac_imports.documents.pdf_text import text_pdf
from valac_imports.documents.recovery import recover_email
from valac_imports.domain.models import Attachment, Email
from valac_imports.integrations import document_links as links
from valac_imports.integrations.gmail_client import message_to_email
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.integrations.storage import LocalStorage
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.jobs.poll_gmail import poll_gmail
from valac_imports.scripts.recover_documents import _NoWriteStorage, load_dump, run


@pytest.fixture
def world(tmp_path):
    repo = InMemoryRepo()
    a = repo.create_stone({"nivoda_order": "NIV-2611-11111111-1", "nivoda_invoice": "NL-111111111",
                          "cert_number": "2567000001", "lab": "GIA", "status": "DELIVERED",
                          "tracking_number": "385000000001"})
    b = repo.create_stone({"nivoda_order": "NIV-2611-11111111-2", "nivoda_invoice": "NL-111111111",
                          "cert_number": "LG844600002", "lab": "IGI", "status": "SHIPPED",
                          "tracking_number": "385000000002"})
    return repo, DocumentService(repo, LocalStorage(tmp_path / "docs")), a, b


def email(*attachments: Attachment, body: str = "", subject: str = "Documentos") -> Email:
    return Email("synthetic-document-mail", "thread", "support@nivoda.com", subject,
                 datetime(2026, 11, 20, tzinfo=timezone.utc), body, attachments=attachments)


def attachment(filename: str, *lines: str) -> Attachment:
    return Attachment(filename, "application/pdf", data=text_pdf(list(lines)))


def test_processed_recovery_is_idempotent_without_workflow_or_alerts(world):
    repo, docs, a, _ = world
    msg = email(attachment("GIA_2567000001.pdf", "GIA Report 2567000001"))
    repo.record_processed(msg.message_id, "old_parser", a["id"], "ok", None)
    before = repo.list_processed()
    alerts = CollectingAlerts()
    engine = Engine(repo, alerts, documents=docs,
                    on_enter_at_customs=lambda _: pytest.fail("must not build drafts"))
    for _ in range(2):
        assert engine.process_email(msg).result == "skipped"
    assert len(repo.list_documents(a["id"])) == 1
    assert repo.list_stones()[0] == a
    assert repo.list_processed() == before
    assert repo.events == [] and alerts.sent == []


def test_poll_recovers_documents_from_processed_messages(world):
    repo, docs, a, _ = world
    msg = email(attachment("GIA_2567000001.pdf", "GIA Report 2567000001"))
    repo.record_processed(msg.message_id, None, a["id"], "ok", None)

    class Gmail:
        def list_message_ids(self, query, max_results):
            return [msg.message_id]

        def get_email(self, message_id):
            return msg

        def get_attachment(self, message_id, attachment_id):
            pytest.fail("inline bytes should be reused")

    assert poll_gmail(Engine(repo, documents=docs), Gmail()) == {"skipped": 1}
    assert len(repo.list_documents(a["id"])) == 1
    assert repo.events == []


def test_multi_stone_documents_use_their_own_evidence_not_every_stone_in_body(world):
    repo, docs, a, b = world
    msg = email(
        attachment("GIA_2567000001.pdf", "GIA Report 2567000001"),
        attachment("IGI_LG844600002.pdf", "IGI Report LG844600002"),
        attachment("invoice.pdf", "Invoice without identifiers"),
        body=f"{a['nivoda_order']} {b['nivoda_order']}",
    )
    result = docs.recover_email(msg)
    assert [i["status"] for i in result["items"]] == ["stored", "stored", "ambiguous"]
    assert {d["kind"] for d in repo.list_documents(a["id"])} == {"certificate"}
    assert {d["kind"] for d in repo.list_documents(b["id"])} == {"certificate"}
    assert all(e["to_status"] is None for e in repo.events)


def test_shared_invoice_is_allowed_only_by_verified_shared_reference(world):
    repo, docs, a, b = world
    shared = email(attachment("NL-111111111.pdf", "NL-111111111",
                              a["nivoda_order"], b["nivoda_order"]))
    result = docs.recover_email(shared)
    assert set(result["items"][0]["stone_ids"]) == {a["id"], b["id"]}
    assert len(repo.documents) == 2
    assert docs.recover_email(shared)["items"][0]["status"] == "duplicate"
    assert len(repo.documents) == 2


def test_base_order_alone_does_not_assign_pdf_to_every_item(world):
    repo, docs, _, _ = world
    result = docs.recover_email(email(attachment("proforma.pdf", "NIV-2611-11111111")))
    assert result["items"][0]["reason"] == "shared_order_without_item_level_evidence"
    assert repo.documents == []
    assert repo.events[0]["source"] == "system"
    assert repo.events[0]["to_status"] is None


def test_conflicting_filename_and_pdf_do_not_union_targets(world):
    repo, docs, a, b = world
    msg = email(attachment(f"proforma_{a['nivoda_order']}.pdf", b["nivoda_order"]))
    assert docs.recover_email(msg)["items"][0]["status"] == "ambiguous"
    assert repo.documents == []


def test_certificate_never_uses_email_only_association_and_checks_lab(world):
    repo, docs, a, _ = world
    for att in (attachment("certificate.pdf", "No report number"),
                attachment("IGI_2567000001.pdf", "IGI Report 2567000001")):
        result = docs.recover_email(email(att, body=a["nivoda_order"]))
        assert result["items"][0]["status"] == "ambiguous"
    assert repo.documents == []


def test_tracking_is_verified_document_evidence(world):
    _, docs, a, b = world
    msg = email(attachment("commercial_invoice.pdf", f"AWB {a['tracking_number']}"),
                body=f"{a['nivoda_order']} {b['nivoda_order']}")
    assert docs.recover_email(msg)["items"][0]["stone_ids"] == [a["id"]]


def test_new_commercial_invoice_requires_one_verified_context_and_no_conflict(world):
    repo, docs, a, b = world
    att = attachment("COMMERCIAL_INVOICE_NL-MX26112609999.pdf", "COMMERCIAL INVOICE NL-MX26112609999")
    ambiguous = docs.recover_email(email(att, body=f"{a['nivoda_order']} {b['nivoda_order']}"))
    assert ambiguous["items"][0]["status"] == "ambiguous"
    assert repo.documents == []
    result = docs.recover_email(email(att, body=f"Pedido {a['nivoda_order']}"))
    assert result["items"][0]["stone_ids"] == [a["id"]]
    assert repo.get_stone(a["id"])["commercial_invoice"] == "NL-MX26112609999"
    conflicting = attachment("COMMERCIAL_INVOICE_NL-MX26112608888.pdf",
                             "COMMERCIAL INVOICE NL-MX26112608888")
    assert docs.recover_email(email(conflicting, body=a["nivoda_order"]))["items"][0]["status"] == "ambiguous"


def test_new_message_without_workflow_parser_can_ingest_a_certificate(world):
    repo, docs, a, _ = world
    engine = Engine(repo, documents=docs)
    msg = email(attachment("GIA_2567000001.pdf", "GIA Report 2567000001"))
    assert engine.process_email(msg).result == "ignored"
    assert len(repo.list_documents(a["id"])) == 1
    assert repo.get_stone(a["id"]) == a
    assert repo.events == []


def test_declared_oversized_attachment_is_not_downloaded(world):
    repo, docs, _, _ = world
    msg = email(Attachment("NL-111111111.pdf", "application/pdf", attachment_id="huge",
                           size=links.MAX_PDF_BYTES + 1))
    result = docs.recover_email(msg, fetch_attachment=lambda *a: pytest.fail("oversized fetch"))
    assert result["items"][0]["reason"] == "pdf_too_large"
    assert repo.documents == []


def test_dry_run_does_not_write_or_fetch_links(world):
    repo, _, a, _ = world
    docs = DocumentService(repo, _NoWriteStorage())
    msg = email(attachment("GIA_2567000001.pdf", "GIA Report 2567000001"),
                body="https://reportcheck.gia.edu/certificate.pdf?secret=synthetic")
    result = recover_email(docs, msg, dry_run=True,
                           fetch_link=lambda _: pytest.fail("dry-run link fetch"))
    assert [i["status"] for i in result["items"]] == ["would_store", "unavailable"]
    assert repo.documents == [] and repo.events == []
    assert repo.get_stone(a["id"]) == a
    assert "secret" not in json.dumps(result)


def test_gmail_html_pdf_hrefs_preserve_plain_body_and_inline_bytes():
    def b64(text):
        return base64.urlsafe_b64encode(text.encode()).decode()

    msg = message_to_email({
        "id": "synthetic-html", "internalDate": "0", "payload": {
            "parts": [
                {"mimeType": "text/plain", "body": {"data": b64("Original plain body")}},
                {"mimeType": "text/html", "body": {"data": b64(
                    '<a href="https://reportcheck.gia.edu/report.pdf?x=1&amp;y=2">PDF</a>'
                    '<a href="https://igi.org/download/123">Download PDF</a>'
                    '<a href="https://nivoda.com/login">Login</a>')}},
                {"mimeType": "application/pdf", "filename": "inline.pdf",
                 "body": {"data": base64.urlsafe_b64encode(b"%PDF-1.4").decode()}}
            ],
        },
    })
    assert msg.body.startswith("Original plain body")
    assert links.email_pdf_links(msg.body) == [
        "https://reportcheck.gia.edu/report.pdf?x=1&y=2", "https://igi.org/download/123"]
    assert msg.attachments[0].data == b"%PDF-1.4"


@pytest.mark.parametrize("url", [
    "http://nivoda.com/a.pdf", "https://localhost/a.pdf", "https://127.0.0.1/a.pdf",
    "https://169.254.169.254/a.pdf", "https://nivoda.com.evil.test/a.pdf",
    "https://evil.nivoda.com/a.pdf", "https://user:pass@nivoda.com/a.pdf",
    "https://nivoda.com:8443/a.pdf", "https://nivoda.com\\@evil.test/a.pdf",
])
def test_non_allowlisted_urls_are_rejected_before_connection(url, monkeypatch):
    monkeypatch.setattr(links, "_PinnedHTTPS", lambda *a, **k: pytest.fail("network forbidden"))
    with pytest.raises(links.DocumentDownloadError, match="url_not_allowed"):
        links.download_pdf(url)


class Response:
    def __init__(self, status=200, data=b"%PDF-1.4 synthetic", **headers):
        self.status, self.data = status, data
        self.headers = {"Content-Type": "application/pdf", **headers}

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read(self, size):
        part, self.data = self.data[:size], self.data[size:]
        return part


def fake_connections(monkeypatch, responses):
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            self.response = responses.pop(0)
            calls.append({"host": host})

        def request(self, method, path, headers):
            calls[-1].update(method=method, path=path, headers=headers)

        def getresponse(self):
            return self.response

        def close(self):
            pass

    monkeypatch.setattr(links, "_PinnedHTTPS", Connection)
    return calls


def test_redirect_is_revalidated_and_no_credentials_are_forwarded(monkeypatch):
    calls = fake_connections(monkeypatch, [
        Response(302, Location="https://www.igi.org/report.pdf?signature=synthetic"),
        Response(),
    ])
    assert links.download_pdf("https://nivoda.com/a.pdf?token=synthetic").startswith(b"%PDF-")
    assert [c["host"] for c in calls] == ["nivoda.com", "www.igi.org"]
    assert all(set(c["headers"]) == {"Accept", "Accept-Encoding"} for c in calls)
    calls = fake_connections(monkeypatch, [
        Response(302, Location="https://127.0.0.1/private.pdf?token=synthetic"),
    ])
    with pytest.raises(links.DocumentDownloadError, match="url_not_allowed"):
        links.download_pdf("https://nivoda.com/a.pdf")
    assert len(calls) == 1


@pytest.mark.parametrize("response,reason", [
    (Response(**{"Content-Type": "text/html"}), "not_pdf_mime"),
    (Response(data=b"<html>human verification</html>"), "not_pdf_signature"),
    (Response(**{"Content-Length": str(links.MAX_PDF_BYTES + 1)}), "pdf_too_large"),
    (Response(403), "http_403"),
])
def test_mime_signature_size_and_human_verification_fail_explicitly(monkeypatch, response, reason):
    fake_connections(monkeypatch, [response])
    with pytest.raises(links.DocumentDownloadError, match=reason):
        links.download_pdf("https://nivoda.com/a.pdf")


def test_streaming_limit_does_not_trust_content_length(monkeypatch):
    monkeypatch.setattr(links, "MAX_PDF_BYTES", 10)
    fake_connections(monkeypatch, [Response(data=b"%PDF-" + b"x" * 10)])
    with pytest.raises(links.DocumentDownloadError, match="pdf_too_large"):
        links.download_pdf("https://nivoda.com/a.pdf")


def test_private_dns_is_blocked_before_socket_connect(monkeypatch):
    monkeypatch.setattr(links.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("10.0.0.1", 443))])
    monkeypatch.setattr(links.socket, "create_connection",
                        lambda *a, **k: pytest.fail("private address connection"))
    with pytest.raises(links.DocumentDownloadError, match="private_address"):
        links._PinnedHTTPS("nivoda.com").connect()


def test_link_recovery_and_redacted_network_failure(world, caplog):
    repo, docs, a, _ = world
    url = "https://reportcheck.gia.edu/GIA_2567000001.pdf?token=synthetic-secret"
    msg = email(body=url)
    result = recover_email(docs, msg, fetch_link=lambda _: text_pdf(["GIA Report 2567000001"]))
    assert result["items"][0]["stone_ids"] == [a["id"]]
    assert len(repo.documents) == 1

    def fail(_):
        raise OSError(url)

    result = recover_email(docs, msg, fetch_link=fail)
    assert result["items"][0]["reason"] == "link_fetch_or_storage_failed"
    assert "synthetic-secret" not in caplog.text + json.dumps(result) + json.dumps(repo.events, default=str)


def test_attachment_network_failure_and_manual_documents_do_not_interrupt_recovery(world):
    repo, docs, a, _ = world
    msg = email(Attachment("NL-111111111.pdf", "application/pdf", attachment_id="missing"),
                Attachment("INE_person.pdf", "application/pdf", attachment_id="private"),
                attachment("GIA_2567000001.pdf", "GIA Report 2567000001"))
    calls = []

    def fail(mid, aid):
        calls.append(aid)
        raise OSError("network unavailable")

    result = docs.recover_email(msg, fetch_attachment=fail)
    assert calls == ["missing"]
    assert [i["status"] for i in result["items"]] == ["error", "ignored", "stored"]
    assert len(repo.list_documents(a["id"])) == 1


def test_old_dump_never_manufactures_pdf_bytes_or_calls_network(tmp_path, world):
    repo, _, a, _ = world
    raw = {"message_id": "dump-synthetic", "from": "support@nivoda.com",
           "subject": "PDF", "date": "2026-11-20T00:00:00+00:00",
           "plaintextBody": "https://nivoda.com/a.pdf?token=synthetic",
           "attachments": [{"filename": "GIA_2567000001.pdf",
                            "pdf_text": ["GIA Report 2567000001"]}]}
    (tmp_path / "mail.json").write_text(json.dumps(raw), encoding="utf-8")
    emails = load_dump(tmp_path, date(2026, 11, 1), 10)
    assert emails[0].attachments[0].data is None
    summary = run(DocumentService(repo, _NoWriteStorage()), emails, dry_run=True,
                  allow_network=False, fetch_attachment=lambda *a: pytest.fail("offline"))
    assert summary["counts"] == {"unavailable": 2}
    assert repo.documents == [] and repo.events == []
    assert repo.get_stone(a["id"]) == a


def test_static_ine_latest_pdf_supersedes_jpg_without_deleting_it(world):
    _, docs, _, _ = world
    docs.put_static("ine", "ine.jpg", b"dummy-jpg")
    assert static_ine_path(docs.storage) == "static/ine.jpg"
    docs.put_static("ine", "ine.pdf", b"dummy-pdf")
    assert static_ine_path(docs.storage) == "static/ine.pdf"
    assert docs.storage.get("static/ine.jpg") == b"dummy-jpg"
    assert json.loads(docs.storage.get("static/ine.current.json")) == {"path": "static/ine.pdf"}


def test_static_ine_legacy_without_marker_preserves_previous_order(world):
    _, docs, _, _ = world
    assert static_ine_path(docs.storage) is None
    docs.storage.put("static/ine.pdf", b"dummy-pdf", "application/pdf")
    assert static_ine_path(docs.storage) == "static/ine.pdf"
    docs.storage.put("static/ine.jpg", b"dummy-jpg", "image/jpeg")
    assert static_ine_path(docs.storage) == "static/ine.jpg"
    assert not docs.storage.exists("static/ine.current.json")


@pytest.mark.parametrize("marker", [
    b"not-json", b"[]", b'{"path":"../ine.pdf"}', b'{"path":"static/csf.pdf"}',
    b'{"path":"static/ine.svg"}', b'{"path":[]}', b'{"path":"static/ine.pdf"}',
])
def test_static_ine_invalid_or_missing_marker_target_never_falls_back(world, marker, caplog):
    _, docs, _, _ = world
    docs.storage.put("static/ine.jpg", b"dummy-jpg", "image/jpeg")
    docs.storage.put("static/ine.current.json", marker, "application/json")
    with pytest.raises(ValueError):
        static_ine_path(docs.storage)
    assert "marcador privado" in caplog.text


def test_static_ine_failed_upload_preserves_current_marker(world, monkeypatch):
    _, docs, _, _ = world
    docs.put_static("ine", "ine.jpg", b"dummy-jpg")
    original_put = docs.storage.put

    def fail_upload(path: str, data: bytes, content_type: str) -> str:
        if path == "static/ine.pdf":
            raise OSError("synthetic upload failure")
        return original_put(path, data, content_type)

    monkeypatch.setattr(docs.storage, "put", fail_upload)
    with pytest.raises(OSError, match="synthetic upload failure"):
        docs.put_static("ine", "ine.pdf", b"dummy-pdf")
    assert static_ine_path(docs.storage) == "static/ine.jpg"


def test_static_ine_marker_write_failure_is_explicit(world, monkeypatch, caplog):
    _, docs, _, _ = world
    original_put = docs.storage.put

    def fail_marker(path: str, data: bytes, content_type: str) -> str:
        if path == "static/ine.current.json":
            raise OSError("synthetic marker failure")
        return original_put(path, data, content_type)

    monkeypatch.setattr(docs.storage, "put", fail_marker)
    with pytest.raises(OSError, match="synthetic marker failure"):
        docs.put_static("ine", "ine.pdf", b"dummy-pdf")
    assert "marcador privado" in caplog.text
