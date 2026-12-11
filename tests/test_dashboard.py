from datetime import date
from html.parser import HTMLParser

import pytest
from conftest import row
from fastapi.testclient import TestClient

from mymoney import analysis
from mymoney.config import Settings
from mymoney.importer import import_workbook
from mymoney.web import create_app


def test_dashboard_uses_current_month_limits_recent_rows_and_keeps_full_trend(db, book):
    import_workbook(
        db,
        book(
            "2026-11-01~2026-12-31.xlsx",
            [
                row("2026-11-30", 1000, "수입"),
                *[row(f"2026-12-{day:02}", -day) for day in range(1, 8)],
            ],
        ),
        exported_at="2026-12-11T00:00:00Z",
    )
    result = analysis.dashboard_summary(db, today=date(2026, 12, 11))
    assert result["current_month"] == "2026-12"
    assert result["transaction_count"] == 7
    assert [r["transaction_date"] for r in result["recent_transactions"]] == [
        "2026-12-07",
        "2026-12-06",
        "2026-12-05",
        "2026-12-04",
        "2026-12-03",
    ]
    assert result["totals"]["income"] == 0
    assert result["totals"]["net_expense"] == 28
    assert [m["income"] for m in result["months"]] == [1000, 0]


def test_dashboard_does_not_show_old_transactions_when_this_month_is_empty(db, book):
    import_workbook(db, book("2026-11-01~2026-11-30.xlsx", [row("2026-11-15")]))
    result = analysis.dashboard_summary(db, today=date(2026, 12, 11))
    assert result["recent_transactions"] == []
    assert result["transaction_count"] == 0
    assert result["totals"]["income"] == 0


def test_asset_history_selects_latest_snapshot_per_korean_month_and_preserves_missing(db, book):
    first = import_workbook(
        db, book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01")]), exported_at="2026-01-31T15:30:00Z"
    )
    second = import_workbook(
        db, book("2026-02-01~2026-02-28.xlsx", [row("2026-02-01")]), exported_at="2026-02-15T00:00:00Z"
    )
    import_workbook(
        db,
        book("2026-03-01~2026-03-31.xlsx", [row("2026-03-01")], snapshots=False),
        exported_at="2026-03-15T00:00:00Z",
    )
    with db:
        db.execute(
            "UPDATE asset_positions SET amount_won=amount_won+100 WHERE import_id=?", (second["import_id"],)
        )
    history = analysis.asset_history(db, "2026-02-01", "2026-03-31")
    assert [point["month"] for point in history] == ["2026-02", "2026-03"]
    assert history[0]["import_id"] == second["import_id"]
    assert history[0]["raw_assets"] == 600
    assert history[0]["debt"] == 100
    assert history[1]["raw_assets"] is None
    assert history[1]["debt"] is None
    assert first["import_id"] != second["import_id"]


def test_dashboard_handles_empty_database_and_year_boundary(db):
    result = analysis.dashboard_summary(db, today=date(2027, 1, 1))
    assert result["current_month"] == "2027-01"
    assert result["asset_history"] == []
    assert result["assets"]["raw_assets"] is None
    assert result["months"] == []


def test_asset_history_does_not_connect_across_a_missing_month(db, book):
    import_workbook(
        db, book("2026-11-01~2026-11-30.xlsx", [row("2026-11-01")]), exported_at="2026-11-15T00:00:00Z"
    )
    import_workbook(
        db, book("2027-01-01~2027-01-31.xlsx", [row("2027-01-01")]), exported_at="2027-01-15T00:00:00Z"
    )
    history = analysis.asset_history(db, "2026-11-01", "2027-01-31")
    assert [point["month"] for point in history] == ["2026-11", "2026-12", "2027-01"]
    assert [point["raw_assets"] for point in history] == [400, None, 400]


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.visible_pages = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "data-page" in attrs and "hidden" not in attrs:
            self.visible_pages.append(attrs["data-page"])


@pytest.mark.parametrize(
    "page", ["dashboard", "analysis", "ledger", "classifications", "assets", "automation"]
)
def test_menu_urls_open_only_the_requested_page(tmp_path, page):
    settings = Settings(tmp_path / "web.sqlite3", tmp_path / "secrets")
    c = TestClient(create_app(settings), base_url="http://127.0.0.1")
    response = c.get("/" + page)
    assert response.status_code == 200
    parser = PageParser()
    parser.feed(response.text)
    assert parser.visible_pages == [page]
    if page == "dashboard":
        assert c.get("/api/dashboard").status_code == 200
        root = PageParser()
        root.feed(c.get("/").text)
        assert root.visible_pages == ["dashboard"]
