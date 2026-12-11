"""Read-only Gmail export retrieval. Tokens never appear in returned data."""

import base64
import binascii
import json
import re
import stat
import tempfile
import zipfile
from datetime import UTC, datetime
from email.utils import getaddresses, parseaddr
from io import BytesIO
from pathlib import Path, PurePosixPath

import httpx
import pyzipper

from .importer import PERIOD, import_workbook, timestamp

LIMIT = 10 * 1024 * 1024
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailReader:
    def __init__(self, token_path, account, client=None):
        if not account or "@" not in account:
            raise ValueError("수신 Gmail 계정을 설정해 주세요.")
        self.credentials = json.loads(Path(token_path).read_text())
        self.token = self.credentials.get("token") or self.credentials.get("access_token")
        self.account = account.lower()
        self.client = client or httpx.Client(timeout=30)

    def close(self):
        self.client.close()

    def get(self, route, params=None):
        for attempt in range(2):
            try:
                r = self.client.get(
                    GMAIL + route, params=params, headers={"Authorization": "Bearer " + (self.token or "")}
                )
                if r.status_code == 401 and attempt == 0:
                    form = {k: self.credentials[k] for k in ["client_id", "client_secret", "refresh_token"]}
                    refreshed = self.client.post(
                        "https://oauth2.googleapis.com/token", data={**form, "grant_type": "refresh_token"}
                    )
                    if refreshed.status_code != 200:
                        raise ValueError("Google 인증을 갱신할 수 없습니다. 기존 연결을 확인해 주세요.")
                    self.token = refreshed.json()["access_token"]
                    continue
                if r.status_code != 200:
                    raise ValueError(f"Gmail 읽기 요청에 실패했습니다(HTTP {r.status_code}).")
                return r.json()
            except httpx.RequestError:
                raise ValueError("Gmail 네트워크 연결을 확인해 주세요.") from None
        raise ValueError("Gmail 인증을 확인해 주세요.")

    def search(self, after=None):
        profile = self.get("/profile")
        if profile.get("emailAddress", "").lower() != self.account:
            raise ValueError("인증된 계정이 설정한 수신 계정과 다릅니다.")
        query = "from:export-noreply@banksalad.com has:attachment -in:spam -in:trash"
        if after:
            query += f" after:{int(datetime.fromisoformat(timestamp(after)).timestamp())}"
        return self.get("/messages", {"q": query, "maxResults": 20}).get("messages", [])

    def message(self, message_id):
        return self.get(f"/messages/{message_id}", {"format": "full"})

    def attachment(self, message_id, part):
        body = part.get("body", {})
        if body.get("size", 0) > LIMIT:
            raise ValueError("첨부파일이 크기 제한을 넘었습니다.")
        if body.get("attachmentId"):
            body = self.get(f"/messages/{message_id}/attachments/{body['attachmentId']}")
        encoded = body.get("data", "")
        if len(encoded) > LIMIT * 1.4:
            raise ValueError("첨부파일이 크기 제한을 넘었습니다.")
        try:
            data = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("첨부파일 인코딩이 올바르지 않습니다.") from None
        if not data or len(data) > LIMIT:
            raise ValueError("첨부파일이 비어 있거나 크기 제한을 넘었습니다.")
        return data


def validate_message(message, account):
    payload = message.get("payload", {})
    headers = payload.get("headers", [])

    def values(name):
        return [h.get("value", "") for h in headers if h.get("name", "").lower() == name.lower()]

    senders = values("from")
    if len(senders) != 1 or parseaddr(senders[0])[1].lower() != "export-noreply@banksalad.com":
        raise ValueError("내보내기 메일 발신자가 일치하지 않습니다.")
    if account.lower() not in {address.lower() for _, address in getaddresses(values("to"))}:
        raise ValueError("내보내기 메일 수신자가 일치하지 않습니다.")
    auth = next(
        (
            x.lower()
            for x in values("authentication-results")
            if x.lower().lstrip().startswith("mx.google.com;")
        ),
        "",
    )
    if not re.search(r"dmarc=pass\b[^;]*header\.from=banksalad\.com\b", auth):
        raise ValueError("메일 발신 도메인의 인증을 확인할 수 없습니다.")
    parts = []

    def visit(part):
        if part.get("filename", "").lower().endswith(".zip"):
            parts.append(part)
        for child in part.get("parts", []):
            visit(child)

    visit(payload)
    if len(parts) != 1:
        raise ValueError("내보내기 ZIP 첨부파일이 정확히 한 개여야 합니다.")
    match = re.search(r"(\d{4}-\d{2}-\d{2})~(\d{4}-\d{2}-\d{2})\.zip$", parts[0]["filename"])
    if not match:
        raise ValueError("첨부파일의 기간 형식을 확인할 수 없습니다.")
    dt = datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC)
    return {
        "attachment": parts[0],
        "period": list(match.groups()),
        "exported_at": dt.isoformat(timespec="seconds"),
    }


def unpack_export(data, password):
    if len(data) > LIMIT:
        raise ValueError("압축파일이 크기 제한을 넘었습니다.")
    try:
        with pyzipper.AESZipFile(BytesIO(data)) as z:
            entries = z.infolist()
            if len(entries) != 1:
                raise ValueError("ZIP에는 엑셀 한 개만 있어야 합니다.")
            entry = entries[0]
            p = PurePosixPath(entry.filename)
            if (
                p.is_absolute()
                or len(p.parts) != 1
                or "\\" in entry.filename
                or not PERIOD.fullmatch(entry.filename)
            ):
                raise ValueError("ZIP 내부 파일 경로 또는 이름이 올바르지 않습니다.")
            if stat.S_ISLNK(entry.external_attr >> 16) or entry.is_dir():
                raise ValueError("ZIP의 링크·디렉터리는 허용하지 않습니다.")
            if entry.file_size > LIMIT or entry.file_size > max(1, entry.compress_size) * 500:
                raise ValueError("압축 해제 크기가 제한을 넘었습니다.")
            content = z.read(entry, pwd=password.encode())
            if len(content) > LIMIT:
                raise ValueError("압축 해제 크기가 제한을 넘었습니다.")
            return entry.filename, content
    except (RuntimeError, NotImplementedError):
        raise ValueError("ZIP 암호 또는 암호화 형식을 확인해 주세요.") from None
    except (zipfile.BadZipFile, pyzipper.BadZipFile):
        raise ValueError("손상되었거나 읽을 수 없는 ZIP입니다.") from None


def collect_latest(db, reader, password, after=None):
    candidates = []
    for item in reader.search(after):
        msg = reader.message(item["id"])
        info = validate_message(msg, reader.account)
        if after and info["exported_at"] < timestamp(after):
            continue
        candidates.append((info["exported_at"], msg, info))
    if not candidates:
        return {"status": "waiting_mail"}
    _, msg, info = max(candidates, key=lambda x: x[0])
    data = reader.attachment(msg["id"], info["attachment"])
    filename, content = unpack_export(data, password)
    if list(PERIOD.fullmatch(filename).groups()) != info["period"]:
        raise ValueError("메일 첨부와 엑셀의 기간이 다릅니다.")
    with tempfile.TemporaryDirectory(prefix="aiagent26-import-") as directory:
        p = Path(directory) / filename
        p.write_bytes(content)
        p.chmod(0o600)
        return import_workbook(db, p, exported_at=info["exported_at"])
