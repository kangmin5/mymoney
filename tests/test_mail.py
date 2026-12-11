import json
import zipfile
from io import BytesIO

import httpx
import pytest
import pyzipper

from aiagent26.mail import GmailReader, unpack_export, validate_message


def message():
    return {
        "id": "synthetic",
        "internalDate": "1797000000000",
        "payload": {
            "headers": [
                {"name": "From", "value": "Banksalad <export-noreply@banksalad.com>"},
                {"name": "To", "value": "test@example.com"},
                {
                    "name": "Authentication-Results",
                    "value": "mx.google.com; dmarc=pass header.from=banksalad.com",
                },
            ],
            "parts": [
                {
                    "mimeType": "multipart/mixed",
                    "parts": [
                        {
                            "filename": "사용자_2026-01-01~2026-12-11.zip",
                            "body": {"attachmentId": "att", "size": 100},
                        }
                    ],
                }
            ],
        },
    }


def test_nested_attachment_and_authenticated_recipient():
    result = validate_message(message(), "test@example.com")
    assert result["attachment"]["body"]["attachmentId"] == "att"
    assert result["period"] == ["2026-01-01", "2026-12-11"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("From", "attacker@example.com"),
        ("To", "other@example.com"),
        ("Authentication-Results", "mx.google.com; dmarc=fail header.from=banksalad.com"),
    ],
)
def test_rejects_untrusted_email(field, value):
    m = message()
    for h in m["payload"]["headers"]:
        if h["name"] == field:
            h["value"] = value
    with pytest.raises(ValueError):
        validate_message(m, "test@example.com")


def test_encrypted_zip_and_wrong_password():
    stream = BytesIO()
    with pyzipper.AESZipFile(stream, "w", encryption=pyzipper.WZ_AES) as z:
        z.setpassword(b"synthetic-test-pass")
        z.writestr("2026-01-01~2026-12-11.xlsx", b"synthetic workbook")
    name, data = unpack_export(stream.getvalue(), "synthetic-test-pass")
    assert name == "2026-01-01~2026-12-11.xlsx"
    assert data == b"synthetic workbook"
    with pytest.raises(ValueError, match="암호"):
        unpack_export(stream.getvalue(), "wrong")


@pytest.mark.parametrize(
    "names",
    [["../2026-01-01~2026-12-11.xlsx"], ["/2026-01-01~2026-12-11.xlsx"], ["a.exe"], ["a.xlsx", "b.xlsx"]],
)
def test_rejects_unsafe_zip_members(names):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name in names:
            z.writestr(name, b"synthetic")
    with pytest.raises(ValueError):
        unpack_export(stream.getvalue(), "")


def test_oauth_refresh_stays_in_memory_and_account_is_verified(tmp_path):
    path = tmp_path / "token.json"
    original = json.dumps(
        {
            "token": "expired-test",
            "refresh_token": "test-refresh",
            "client_id": "test-id",
            "client_secret": "test-secret",
        }
    )
    path.write_text(original)

    def handle(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "fresh-test"})
        if request.headers.get("Authorization") == "Bearer expired-test":
            return httpx.Response(401)
        if request.url.path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "test@example.com"})
        return httpx.Response(200, json={"messages": []})

    reader = GmailReader(path, "test@example.com", httpx.Client(transport=httpx.MockTransport(handle)))
    assert reader.search(after="2026-12-11T00:00:00Z") == []
    assert path.read_text() == original
