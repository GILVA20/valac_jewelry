import base64
from decimal import Decimal

import pytest

from valac_imports.config import MissingConfigError, load_settings
from valac_imports.domain.models import to_decimal
from valac_imports.integrations.gmail_client import DraftsDisabledError, GmailClient, message_to_email
from valac_imports.scripts import list_nivoda


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_list_nivoda_fails_clearly_without_gmail_credentials(capsys):
    assert list_nivoda.main([]) == 2
    err = capsys.readouterr().err
    assert "GMAIL_CLIENT_ID" in err and "GMAIL_REFRESH_TOKEN" in err


def test_require_lists_missing_names():
    with pytest.raises(MissingConfigError) as exc:
        load_settings().require("Supabase", "supabase_url", "supabase_service_role_key")
    assert exc.value.names == ["SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"]


def test_message_to_email_extracts_plaintext_and_attachments():
    msg = {
        "id": "m1", "threadId": "t1", "labelIds": ["INBOX"],
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [{"name": "From", "value": "Nivoda <invoicing@nivoda.com>"},
                        {"name": "Subject", "value": "Factura NL-306195041 de Nivoda"},
                        {"name": "Date", "value": "Mon, 23 Nov 2026 10:00:00 -0600"},
                        {"name": "Message-ID", "value": "<abc@nivoda.com>"}],
            "parts": [
                {"mimeType": "multipart/alternative", "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64("Factura Pagada")}},
                    {"mimeType": "text/html", "body": {"data": _b64("<p>ignorar</p>")}},
                ]},
                {"mimeType": "application/pdf", "filename": "NL-306195041.pdf",
                 "body": {"attachmentId": "att1", "size": 1234}},
            ],
        },
    }
    email = message_to_email(msg)
    assert email.body == "Factura Pagada"
    assert email.sender_address == "invoicing@nivoda.com"
    assert email.attachments[0].attachment_id == "att1"
    assert email.rfc_message_id == "<abc@nivoda.com>"


def test_html_only_body_is_converted_to_text():
    msg = {"id": "m2", "payload": {"mimeType": "text/html", "headers": [],
                                   "body": {"data": _b64("<table><tr><td>Total:</td><td>USD 1189.49</td></tr></table>")}},
           "internalDate": "0"}
    assert "Total: | USD 1189.49" in message_to_email(msg).body


def test_drafts_blocked_by_default():
    with pytest.raises(DraftsDisabledError):
        GmailClient(service=object()).create_draft(b"raw", "t1")


@pytest.mark.parametrize("raw,expected", [("1,189.49", "1189.49"), (1010.39, "1010.39"),
                                          ("24.99", "24.99"), (None, None)])
def test_to_decimal(raw, expected):
    assert to_decimal(raw) == (Decimal(expected) if expected else None)


def test_to_decimal_rejects_garbage():
    with pytest.raises(ValueError):
        to_decimal("USD abc")


def test_gmail_client_throttles_and_retries():
    clock = {"t": 0.0}
    sleeps = []

    class Req:
        def __init__(self):
            self.kw = None

        def execute(self, **kw):
            self.kw = kw
            return {}

    client = GmailClient(object(), min_interval=0.2, sleep=sleeps.append, clock=lambda: clock["t"])
    first, second = Req(), Req()
    client._run(first)
    clock["t"] += 0.05
    client._run(second)
    assert sleeps == [pytest.approx(0.15)]
    assert first.kw == {"num_retries": 7}
