from conftest import row

from aiagent26.analysis import summarize
from aiagent26.importer import import_workbook


def test_refunds_transfers_and_month_boundary(db, book):
    p = book(
        "2026-01-01~2026-02-28.xlsx",
        [
            row("2026-01-31", -100),
            row("2026-01-31", 20),
            row("2026-02-01", 200, "수입"),
            row("2026-02-01", -300, "이체"),
        ],
    )
    import_workbook(db, p)
    result = summarize(db)
    assert result["totals"] == {
        "income": 200,
        "gross_expense": 100,
        "refunds": 20,
        "net_expense": 80,
        "transfers_in": 0,
        "transfers_out": 300,
    }
    assert [m["month"] for m in result["months"]] == ["2026-01", "2026-02"]
    assert summarize(db, "2026-02-01", "2026-02-28")["totals"]["net_expense"] == 0


def test_overdraft_warning_prevents_confirmed_net_worth(db, book):
    p = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01")])
    import_workbook(db, p)
    r = summarize(db)
    assert r["assets"]["raw_assets"] == 400
    assert r["assets"]["debt"] == 100
    assert r["assets"]["net_assets_confirmed"] is None
    assert "overdraft_duplicate" in [x["code"] for x in r["warnings"]]
    assert r["savings_rate"] is None


def test_latest_snapshot_is_not_added_to_old_snapshot(db, book):
    import_workbook(
        db, book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01")]), exported_at="2026-02-01T00:00:00Z"
    )
    import_workbook(
        db, book("2026-02-01~2026-02-28.xlsx", [row("2026-02-01")]), exported_at="2026-03-01T00:00:00Z"
    )
    r = summarize(db)
    assert r["assets"]["debt"] == 100
    assert r["assets"]["investment_value"] == 500
    assert r["assets"]["investment_pl"] == -100


def test_empty_database_does_not_claim_zero_assets(db):
    r = summarize(db)
    assert r["transaction_count"] == 0
    assert r["assets"]["raw_assets"] is None
    assert r["as_of"] is None
