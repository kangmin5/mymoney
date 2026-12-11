from conftest import row
from fastapi.testclient import TestClient

from mymoney.config import Settings
from mymoney.db import connect
from mymoney.importer import import_workbook
from mymoney.web import create_app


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


def test_ledger_and_summary_agree_on_inclusive_period(tmp_path, book):
    c, settings = client(tmp_path)
    workbook = book(
        "2026-01-01~2026-02-28.xlsx",
        [
            row("2026-01-31", -500),
            row("2026-02-01", -100),
            row("2026-02-28", -200),
            row("2026-02-28", -300),
        ],
    )
    db = connect(settings.db_path)
    try:
        import_workbook(db, workbook)
    finally:
        db.close()

    params = {"start": "2026-02-01", "end": "2026-02-28", "limit": 2}
    result = c.get("/api/transactions", params=params)
    assert result.status_code == 200
    first = result.json()
    assert first["total"] == 3
    assert [item["amount"] for item in first["items"]] == [-300, -200]
    assert len(first["items"][0]) == 10
    second = c.get("/api/transactions", params={**params, "page": 2}).json()
    assert [item["transaction_date"] for item in second["items"]] == ["2026-02-01"]
    summary = c.get("/api/summary", params=params).json()
    assert summary["transaction_count"] == first["total"]
    assert summary["totals"]["net_expense"] == 600
    assert c.get("/api/transactions", params={"start": "2026-03-01", "end": "2026-02-28"}).status_code == 400
