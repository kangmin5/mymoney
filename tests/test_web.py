from fastapi.testclient import TestClient

from aiagent26.config import Settings
from aiagent26.web import create_app


def client(tmp_path):
    s = Settings(tmp_path / "db.sqlite3", tmp_path / "secrets", account="test@example.com")
    return TestClient(create_app(s), base_url="http://127.0.0.1"), s


def test_dashboard_and_safe_empty_summary(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/").status_code == 200
    r = c.get("/api/summary")
    assert r.status_code == 200
    assert r.json()["assets"]["raw_assets"] is None


def test_mutation_requires_browser_session_and_blocks_cross_origin(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/api/jobs").status_code == 403
    c.get("/")
    assert (
        c.post(
            "/api/jobs", headers={"X-Aiagent-Request": "browser", "Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert c.post("/api/jobs", headers={"X-Aiagent-Request": "browser"}).status_code == 200


def test_device_secret_only_reaches_authenticated_worker(tmp_path):
    c, s = client(tmp_path)
    s.set_secret("zip-password", "1234")
    c.get("/")
    c.post("/api/jobs", headers={"X-Aiagent-Request": "browser"})
    assert c.post("/api/device/claim", json={"worker": "mac"}).status_code == 401
    r = c.post(
        "/api/device/claim", json={"worker": "mac"}, headers={"Authorization": "Bearer " + s.worker_token()}
    )
    assert r.status_code == 200
    assert r.json()["password"] == "1234"
    assert "1234" not in c.get("/api/status").text
    assert "1234" not in c.get("/api/summary").text


def test_untrusted_host_rejected(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/", headers={"Host": "evil.example"}).status_code == 400
