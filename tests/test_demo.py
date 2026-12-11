import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from mymoney.analysis import dashboard_summary, summarize
from mymoney.config import Settings
from mymoney.db import connect
from mymoney.demo import create_demo
from mymoney.web import create_app


@pytest.fixture
def demo_path(tmp_path):
    path = tmp_path / "demo.sqlite3"
    create_demo(path)
    return path


def test_demo_is_a_full_year_with_agreed_salary_family_and_net_assets(demo_path):
    with connect(demo_path) as db:
        info = json.loads(
            db.execute("SELECT description FROM dataset_notes WHERE name='demo_persona'").fetchone()[0]
        )
        assert info["annual_gross_salary"] == 150_000_000
        assert info["children"] == ["고등학생", "중학생"]
        assert info["period"] == ["2025-12-12", "2026-12-11"]
        summary = summarize(db)
        assert summary["assets"]["net_assets_confirmed"] == 1_500_000_000
        opening_net_assets = (
            1_210_000_000
            + 200_000_000
            + 180_000_000
            + info["opening_cash"]
            - info["opening_mortgage"]
            - sum(info["opening_card_liabilities"].values())
        )
        assert summary["assets"]["net_assets_confirmed"] - opening_net_assets == (
            summary["totals"]["income"] - summary["totals"]["net_expense"] + 58_000_000
        )
        salary = db.execute(
            "SELECT SUM(amount) FROM transactions WHERE description LIKE '가상 한빛테크%'"
        ).fetchone()[0]
        assert salary == 117_600_000
        assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] > 1000
        assert db.execute("SELECT MIN(transaction_date),MAX(transaction_date) FROM transactions").fetchone()[
            :
        ] == ("2025-12-12", "2026-12-11")
        assert (
            db.execute("SELECT COUNT(*) FROM transactions WHERE description LIKE '%고등%'").fetchone()[0]
            >= 12
        )
        assert (
            db.execute("SELECT COUNT(*) FROM transactions WHERE description LIKE '%중등%'").fetchone()[0]
            >= 12
        )
        assert (
            db.execute("SELECT COUNT(*) FROM transactions WHERE description LIKE '%용돈%'").fetchone()[0]
            >= 24
        )
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        dashboard = dashboard_summary(db, today=date(2026, 12, 11))
        assert len(dashboard["months"]) == 12
        assert len(dashboard["asset_history"]) == 12
        assert len(dashboard["recent_transactions"]) == 5


def test_demo_card_bills_are_transfers_and_snapshot_cash_reconciles(demo_path):
    with connect(demo_path) as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM transactions WHERE description LIKE '%카드대금%' AND transaction_type!='이체'"
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM transactions WHERE payment_method LIKE '%카드' AND transaction_type='지출'"
            ).fetchone()[0]
            > 300
        )
        info = json.loads(
            db.execute("SELECT description FROM dataset_notes WHERE name='demo_persona'").fetchone()[0]
        )
        for snapshot in db.execute("SELECT id,period_end FROM imports ORDER BY period_end"):
            movement = db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE payment_method='가상 생활통장' AND transaction_date<=?",
                (snapshot["period_end"],),
            ).fetchone()[0]
            cash = db.execute(
                "SELECT amount_won FROM asset_positions WHERE import_id=? AND product_name='가상 생활통장'",
                (snapshot["id"],),
            ).fetchone()[0]
            assert cash == info["opening_cash"] + movement
            for card in ("가상 패밀리카드", "가상 데일리카드"):
                unpaid = db.execute(
                    "SELECT balance_won FROM loan_positions WHERE import_id=? AND product_name=?",
                    (snapshot["id"], card),
                ).fetchone()[0]
                assert unpaid >= 0
                card_movement = db.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE payment_method=? AND transaction_date<=?",
                    (card, snapshot["period_end"]),
                ).fetchone()[0]
                assert unpaid == info["opening_card_liabilities"][card] - card_movement


def test_demo_never_overwrites_an_existing_file(tmp_path):
    path = tmp_path / "personal.sqlite3"
    path.write_bytes(b"do not modify personal data")
    with pytest.raises(ValueError, match="존재"):
        create_demo(path)
    assert path.read_bytes() == b"do not modify personal data"


def test_demo_generation_is_reproducible(tmp_path):
    paths = [tmp_path / "first.sqlite3", tmp_path / "second.sqlite3"]
    for path in paths:
        create_demo(path)
    with connect(paths[0]) as first, connect(paths[1]) as second:
        assert [tuple(r) for r in first.execute("SELECT * FROM transactions")] == [
            tuple(r) for r in second.execute("SELECT * FROM transactions")
        ]


def test_demo_cli_ignores_personal_default_db_and_never_initializes_it(tmp_path, monkeypatch, capsys):
    from mymoney.cli import main

    personal = tmp_path / "personal.sqlite3"
    personal.write_bytes(b"private file must remain unchanged")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AIAGENT_DB", str(personal))
    monkeypatch.setattr("sys.argv", ["mymoney", "demo-data"])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "created"
    assert (tmp_path / "data/demo/banksalad-demo.sqlite3").is_file()
    assert personal.read_bytes() == b"private file must remain unchanged"


def test_demo_ui_identifies_synthetic_data_and_blocks_real_collection(demo_path, tmp_path):
    settings = Settings(demo_path, tmp_path / "demo-secrets")
    c = TestClient(create_app(settings), base_url="http://127.0.0.1")
    page = c.get("/")
    assert "가상 데이터" in page.text
    assert c.get("/api/status").json()["demo"] is True
    for endpoint in ("/api/jobs", "/api/collect", "/api/settings/password"):
        assert c.post(endpoint, headers={"X-Aiagent-Request": "browser"}, json={}).status_code == 409
    item = c.get("/api/transactions").json()["items"][0]
    assert (
        c.post(
            "/api/transactions/note",
            headers={"X-Aiagent-Request": "browser"},
            json={"key": item["key"], "note": "가상 메모 편집"},
        ).status_code
        == 200
    )
