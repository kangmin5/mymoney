import sqlite3

import pytest
from conftest import row
from fastapi.testclient import TestClient

from mymoney.config import Settings
from mymoney.db import connect, initialize
from mymoney.importer import import_workbook
from mymoney.web import create_app


@pytest.fixture
def dashboard(tmp_path, book):
    settings = Settings(tmp_path / "test.sqlite3", tmp_path / "secrets")
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as c:
        with connect(settings.db_path) as db:
            import_workbook(
                db,
                book(
                    "2026-01-01~2026-02-28.xlsx",
                    [
                        row("2026-01-02", 3000, "이체", "합성 회사"),
                        row("2026-02-02", 4000, "이체", "합성 회사"),
                        row("2026-02-03", -500, "이체", "합성 구매"),
                        row("2026-02-04", 100, "이체", "다른 입금"),
                    ],
                ),
            )
        c.get("/")
        yield c


HEADERS = {"X-Aiagent-Request": "browser"}


def test_rule_updates_ledger_months_and_one_transaction_exception(dashboard):
    c = dashboard
    rule = {
        "contains": "합성 회사",
        "direction": "입금",
        "category": "근로소득",
        "subcategory": "정기급여",
        "transaction_type": "수입",
    }
    response = c.post("/api/classification/rules", headers=HEADERS, json=rule)
    assert response.status_code == 200
    rule_id = response.json()["id"]
    items = c.get("/api/transactions").json()["items"]
    salaries = [item for item in items if item["description"] == "합성 회사"]
    assert [
        (r["effective_category"], r["effective_subcategory"], r["effective_transaction_type"])
        for r in salaries
    ] == [("근로소득", "정기급여", "수입")] * 2
    assert all(r["transaction_type"] == "이체" and r["category"] == "생활" for r in salaries)
    assert all(r["classification_rule_id"] == rule_id for r in salaries)
    assert [m["income"] for m in c.get("/api/summary").json()["months"]] == [3000, 4000]

    key = salaries[0]["key"]
    override = {"key": key, "category": "자금이동", "subcategory": "내 계좌", "transaction_type": "이체"}
    assert c.post("/api/classification/override", headers=HEADERS, json=override).status_code == 200
    assert c.get("/api/summary").json()["totals"]["income"] == 3000
    changed = c.get("/api/transactions", params={"start": "2026-02-01"}).json()["items"][-1]
    assert (changed["effective_category"], changed["classification_source"]) == ("자금이동", "manual")

    rule.update(id=rule_id, category="수입", subcategory="월급")
    response = c.post("/api/classification/rules", headers=HEADERS, json=rule)
    assert response.status_code == 200
    rule["id"] = response.json()["id"]
    items = c.get("/api/transactions").json()["items"]
    assert next(r for r in items if r["key"] == key)["effective_category"] == "자금이동"
    assert items[-1]["effective_subcategory"] == "월급"
    assert (
        c.post(
            "/api/classification/override", headers=HEADERS, json={"key": key, "category": None}
        ).status_code
        == 200
    )
    assert c.get("/api/summary").json()["totals"]["income"] == 7000
    assert c.post(f"/api/classification/rules/{rule_id}/remove", headers=HEADERS, json={}).status_code == 200
    assert c.get("/api/summary").json()["totals"]["income"] == 0


def test_original_category_conditions_and_expense_analysis(dashboard):
    c = dashboard
    rule = {
        "direction": "출금",
        "match_category": "생활",
        "match_subcategory": "기타",
        "category": "생활비",
        "subcategory": "쇼핑",
        "transaction_type": "지출",
    }
    response = c.post("/api/classification/rules", headers=HEADERS, json=rule)
    assert response.status_code == 200
    rule["id"] = response.json()["id"]
    s = c.get("/api/summary").json()
    assert s["totals"]["net_expense"] == 500
    assert s["totals"]["transfers_out"] == 0
    assert s["categories"] == [{"category": "생활비", "amount": 500}]
    assert s["months"][1]["net_expense"] == 500
    rule.update(match_subcategory="일치하지 않음", category="무관")
    assert c.post("/api/classification/rules", headers=HEADERS, json=rule).status_code == 200
    assert c.get("/api/summary").json()["totals"]["net_expense"] == 0


def test_rules_apply_to_later_imports_and_keep_first_rule_priority(db, book):
    from mymoney.analysis import summarize
    from mymoney.classification import Rule, save_rule

    import_workbook(db, book("2026-01-01~2026-01-31.xlsx", [row("2026-01-02", 3000, "이체", "합성 회사")]))
    save_rule(
        db,
        Rule(
            contains="회사",
            direction="입금",
            category="근로소득",
            subcategory="급여",
            transaction_type="수입",
        ),
    )
    save_rule(db, Rule(contains="회사", direction="입금", category="자금이동", transaction_type="이체"))
    import_workbook(db, book("2026-02-01~2026-02-28.xlsx", [row("2026-02-02", 4000, "이체", "합성 회사")]))
    s = summarize(db)
    assert s["totals"]["income"] == 7000
    assert s["totals"]["transfers_in"] == 0
    assert all(item["subcategory"] == "급여" for item in s["classifications"])


def test_rule_needs_condition_and_valid_transaction_type(dashboard):
    c = dashboard
    for rule in [
        {"direction": "입금", "category": "수입"},
        {"direction": "입금", "contains": "회사", "category": "수입", "transaction_type": "기타"},
    ]:
        assert c.post("/api/classification/rules", headers=HEADERS, json=rule).status_code == 422


def test_rule_additional_description_updates_and_single_override(dashboard):
    c = dashboard
    rule = {
        "contains": "합성 회사",
        "direction": "입금",
        "category": "근로소득",
        "transaction_type": "수입",
        "additional_description": "정기 급여 입금",
    }
    response = c.post("/api/classification/rules", headers=HEADERS, json=rule)
    assert response.status_code == 200
    rule["id"] = response.json()["id"]
    assert c.get("/api/classification/rules").json()[0]["additional_description"] == "정기 급여 입금"
    items = c.get("/api/transactions").json()["items"]
    salaries = [r for r in items if r["description"] == "합성 회사"]
    assert [r["additional_description"] for r in salaries] == ["정기 급여 입금"] * 2
    key = salaries[0]["key"]
    assert (
        c.post(
            "/api/transactions/note", headers=HEADERS, json={"key": key, "note": "이 거래의 확인 사항"}
        ).status_code
        == 200
    )
    assert (
        c.post(
            "/api/classification/override",
            headers=HEADERS,
            json={
                "key": key,
                "category": "근로소득",
                "additional_description": "이번 건은 소급 지급",
                "transaction_type": "수입",
            },
        ).status_code
        == 200
    )
    rule["additional_description"] = "매월 급여"
    assert c.post("/api/classification/rules", headers=HEADERS, json=rule).status_code == 200
    items = c.get("/api/transactions").json()["items"]
    assert next(r for r in items if r["key"] == key)["additional_description"] == "이번 건은 소급 지급"
    assert items[-1]["additional_description"] == "매월 급여"
    assert (
        c.post(
            "/api/classification/override", headers=HEADERS, json={"key": key, "category": None}
        ).status_code
        == 200
    )
    assert (
        next(r for r in c.get("/api/transactions").json()["items"] if r["key"] == key)[
            "additional_description"
        ]
        == "매월 급여"
    )
    assert c.get("/api/summary").json()["totals"]["income"] == 7000
    assert (
        c.post(f"/api/classification/rules/{rule['id']}/remove", headers=HEADERS, json={}).status_code == 200
    )
    item = next(r for r in c.get("/api/transactions").json()["items"] if r["key"] == key)
    assert item["additional_description"] == ""
    assert item["user_note"] == "이 거래의 확인 사항"


def test_personal_note_is_independent_persistent_and_clearable(tmp_path, book):
    settings = Settings(tmp_path / "notes.sqlite3", tmp_path / "secrets")
    c = TestClient(create_app(settings), base_url="http://127.0.0.1")
    raw = row("2026-01-02", 3000, "이체", "합성 회사")
    raw[-1] = "가져온 원본 메모"
    with connect(settings.db_path) as db:
        import_workbook(
            db, book("2026-01-01~2026-01-31.xlsx", [raw, raw]), exported_at="2026-02-01T00:00:00Z"
        )
    items = c.get("/api/transactions").json()["items"]
    key = items[0]["key"]
    payload = {"key": key, "note": "개인 메모\n입금 확인 완료 <script>내용</script>"}
    assert c.post("/api/transactions/note", json=payload).status_code == 403
    c.get("/")
    assert c.post("/api/transactions/note", headers=HEADERS, json=payload).status_code == 200
    items = c.get("/api/transactions").json()["items"]
    assert [r["user_note"] for r in items] == [payload["note"], ""]
    assert all(r["memo"] == "가져온 원본 메모" and r["classification_source"] is None for r in items)
    before = c.get("/api/summary").json()["totals"]
    with connect(settings.db_path) as db:
        updated_raw = raw.copy()
        updated_raw[3] = "변경된 원본 대분류"
        replacement = book("2026-01-01~2026-01-31-new.xlsx", [updated_raw, updated_raw])
        result = import_workbook(
            db, replacement, exported_at="2026-02-02T00:00:00Z", period=("2026-01-01", "2026-01-31")
        )
        assert result["status"] == "accepted"
    fresh = TestClient(create_app(settings), base_url="http://127.0.0.1")
    assert fresh.get("/api/transactions").json()["items"][0]["user_note"] == payload["note"]
    assert fresh.get("/api/summary").json()["totals"] == before
    assert (
        c.post(
            "/api/transactions/note", headers=HEADERS, json={"key": key, "note": "수정한 메모"}
        ).status_code
        == 200
    )
    assert c.get("/api/transactions").json()["items"][0]["user_note"] == "수정한 메모"
    assert (
        c.post("/api/transactions/note", headers=HEADERS, json={"key": key, "note": "   "}).status_code == 200
    )
    assert c.get("/api/transactions").json()["items"][0]["user_note"] == ""


def test_note_validation_and_missing_transaction(dashboard):
    c = dashboard
    key = c.get("/api/transactions").json()["items"][0]["key"]
    assert (
        c.post(
            "/api/transactions/note", headers=HEADERS, json={"key": "0" * 64 + ":1", "note": "없음"}
        ).status_code
        == 404
    )
    assert (
        c.post("/api/transactions/note", headers=HEADERS, json={"key": key, "note": "x" * 2001}).status_code
        == 422
    )
    assert (
        c.post(
            "/api/transactions/note",
            headers={**HEADERS, "Origin": "https://example.com"},
            json={"key": key, "note": "외부"},
        ).status_code
        == 403
    )


def test_v4_migration_adds_notes_without_changing_classifications(tmp_path):
    path = tmp_path / "v4.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE classification_rules (
              id INTEGER PRIMARY KEY AUTOINCREMENT, contains TEXT NOT NULL, direction TEXT NOT NULL,
              minimum INTEGER, maximum INTEGER, category TEXT NOT NULL, subcategory TEXT,
              transaction_type TEXT, match_category TEXT, match_subcategory TEXT);
            CREATE TABLE classification_overrides (
              transaction_key TEXT PRIMARY KEY, category TEXT NOT NULL, subcategory TEXT, transaction_type TEXT);
            INSERT INTO classification_rules VALUES (1, '회사', '입금', NULL, NULL, '소득', '급여', '수입', NULL, NULL);
            INSERT INTO classification_overrides VALUES ('old-key', '생활비', '식비', '지출');
            PRAGMA user_version=4;
        """)
    initialize(path)
    initialize(path)
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 5
        rule = db.execute("SELECT * FROM classification_rules").fetchone()
        assert (rule["category"], rule["subcategory"], rule["transaction_type"]) == ("소득", "급여", "수입")
        assert not rule["additional_description"]
        assert db.execute("SELECT category FROM classification_overrides").fetchone()[0] == "생활비"
        assert db.execute("SELECT COUNT(*) FROM transaction_notes").fetchone()[0] == 0
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert len(list(tmp_path.glob("v4.sqlite3.backup-*"))) == 1


def test_v3_migration_preserves_rules_overrides_and_creates_backup(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE classification_rules (
              id INTEGER PRIMARY KEY AUTOINCREMENT, contains TEXT NOT NULL, direction TEXT NOT NULL,
              minimum INTEGER, maximum INTEGER, category TEXT NOT NULL);
            CREATE TABLE classification_overrides (transaction_key TEXT PRIMARY KEY, category TEXT NOT NULL);
            INSERT INTO classification_rules VALUES (1, '회사', '입금', 2000, NULL, '급여');
            INSERT INTO classification_overrides VALUES ('old-key', '식비');
            CREATE TABLE untouched (value TEXT);
            INSERT INTO untouched VALUES ('원본 보존');
            PRAGMA user_version=3;
        """)
    initialize(path)
    initialize(path)
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 5
        rule = db.execute("SELECT * FROM classification_rules").fetchone()
        assert (rule["category"], rule["subcategory"], rule["transaction_type"]) == ("급여", None, None)
        assert db.execute("SELECT category FROM classification_overrides").fetchone()[0] == "식비"
        assert db.execute("SELECT value FROM untouched").fetchone()[0] == "원본 보존"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    backups = list(tmp_path.glob("old.sqlite3.backup-*"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == 3
