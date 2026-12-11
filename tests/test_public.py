import hashlib

import pytest
from fastapi.testclient import TestClient

from mymoney.config import Settings
from mymoney.db import initialize
from mymoney.demo import create_demo
from mymoney.web import create_app


@pytest.fixture
def public_app(tmp_path):
    seed = tmp_path / "seed.sqlite3"
    create_demo(seed)
    settings = Settings(seed, tmp_path / "secrets", public_demo=True, session_dir=tmp_path / "visitors")
    return create_app(settings), seed


def test_public_visitors_have_independent_notes_and_classifications(public_app):
    app, seed = public_app
    seed_hash = hashlib.sha256(seed.read_bytes()).hexdigest()
    a = TestClient(app, base_url="https://www.utosoftware.com")
    b = TestClient(app, base_url="https://www.utosoftware.com")
    response = a.get("/")
    b.get("/ledger")
    assert "Secure" in response.headers["set-cookie"]
    assert a.cookies.get("aiagent-session") != b.cookies.get("aiagent-session")
    item = a.get("/api/transactions").json()["items"][0]
    headers = {"X-Aiagent-Request": "browser", "Origin": "https://www.utosoftware.com"}
    assert (
        a.post(
            "/api/transactions/note", headers=headers, json={"key": item["key"], "note": "A의 메모"}
        ).status_code
        == 200
    )
    assert (
        a.post(
            "/api/classification/override", headers=headers, json={"key": item["key"], "category": "A의 분류"}
        ).status_code
        == 200
    )
    assert a.get("/api/transactions").json()["items"][0]["user_note"] == "A의 메모"
    other = b.get("/api/transactions").json()["items"][0]
    assert other["user_note"] != "A의 메모"
    assert other["custom_category"] != "A의 분류"
    assert hashlib.sha256(seed.read_bytes()).hexdigest() == seed_hash


def test_public_host_origin_and_collection_guards(public_app):
    app, _ = public_app
    c = TestClient(app, base_url="https://www.utosoftware.com")
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/summary").status_code == 403
    assert c.get("/", headers={"Host": "evil.example"}).status_code == 400
    insecure = TestClient(app, base_url="http://www.utosoftware.com", follow_redirects=False)
    redirect = insecure.get("/ledger?month=2026-12")
    assert redirect.status_code == 308
    assert redirect.headers["location"] == "https://www.utosoftware.com/ledger?month=2026-12"
    c.get("/")
    assert c.get("/api/status").json()["demo"] is True
    headers = {"X-Aiagent-Request": "browser"}
    for path in ("/api/collect", "/api/jobs", "/api/settings/password"):
        assert c.post(path, headers=headers, json={}).status_code == 409
    item = c.get("/api/transactions").json()["items"][0]
    assert (
        c.post(
            "/api/transactions/note",
            headers={**headers, "Origin": "https://evil.example"},
            json={"key": item["key"], "note": "차단"},
        ).status_code
        == 403
    )


def test_public_mode_refuses_personal_db_without_modifying_it(tmp_path):
    path = tmp_path / "personal.sqlite3"
    initialize(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="가상"):
        create_app(Settings(path, tmp_path / "secrets", public_demo=True))
    assert path.read_bytes() == before


def test_visitor_store_expires_idle_sessions_and_limits_capacity(tmp_path):
    from mymoney.public_sessions import SessionCapacityError, VisitorSessions

    seed = tmp_path / "seed.sqlite3"
    create_demo(seed)
    clock = [0]
    store = VisitorSessions(seed, tmp_path / "visitors", ttl=10, capacity=1, clock=lambda: clock[0])
    first = store.acquire(None, create=True)
    assert first.path.is_file()
    with pytest.raises(SessionCapacityError):
        store.acquire(None, create=True)
    clock[0] = 11
    # A borrowed DB must survive cleanup until its request finishes.
    with pytest.raises(SessionCapacityError):
        store.acquire(None, create=True)
    store.release(first)
    second = store.acquire(None, create=True)
    assert second.token != first.token
    assert not first.path.exists()
    assert store.acquire("../../seed.sqlite3", create=False) is None
    store.release(second)
