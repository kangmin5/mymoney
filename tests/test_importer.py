import pytest
from conftest import HEADERS, row

from aiagent26.importer import import_workbook


def test_overlap_replaces_days_preserves_history_and_legitimate_twins(db, book):
    old = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01"), row("2026-01-15"), row("2026-01-16")])
    new = book("2026-01-15~2026-02-28.xlsx", [row("2026-01-15", -20), row("2026-01-15", -20)])
    import_workbook(db, old, exported_at="2026-02-01T00:00:00+00:00")
    import_workbook(db, new, exported_at="2026-03-01T00:00:00+00:00")
    assert db.execute("SELECT COUNT(*),SUM(amount) FROM transactions").fetchone()[:] == (3, -50)
    assert db.execute("SELECT COUNT(*) FROM transaction_records").fetchone()[0] == 5
    assert (
        db.execute("SELECT COUNT(*) FROM transactions WHERE transaction_date='2026-01-16'").fetchone()[0] == 0
    )


def test_export_timestamp_beats_period_end_and_import_order(db, book):
    newer = book("2026-01-01~2026-01-10.xlsx", [row("2026-01-02", -20)])
    older = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-02", -10), row("2026-01-20", -30)])
    import_workbook(db, newer, exported_at="2026-03-02T00:00:00Z")
    import_workbook(db, older, exported_at="2026-03-01T00:00:00Z")
    assert db.execute("SELECT SUM(amount) FROM transactions").fetchone()[0] == -50


def test_reimport_is_idempotent(db, book):
    p = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01")])
    import_workbook(db, p)
    assert import_workbook(db, p)["status"] == "duplicate"
    assert db.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1


def test_empty_and_abrupt_loss_wait_for_review_without_hiding_existing(db, book):
    p = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-02", -i) for i in range(1, 11)])
    import_workbook(db, p, exported_at="2026-02-01T00:00:00Z")
    p = book("2026-01-01~2026-02-28.xlsx", [])
    result = import_workbook(db, p, exported_at="2026-03-01T00:00:00Z")
    assert result["status"] == "review_required"
    assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 10


def test_ambiguous_timestamp_cannot_silently_replace_changed_data(db, book):
    p = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-02")])
    import_workbook(db, p)
    p = book("2026-01-01~2026-02-01.xlsx", [row("2026-01-02", -11)])
    assert import_workbook(db, p)["status"] == "review_required"
    assert db.execute("SELECT SUM(amount) FROM transactions").fetchone()[0] == -10


@pytest.mark.parametrize("mutation", ["outside", "formula", "currency", "missing_header", "duplicate_header"])
def test_invalid_input_is_atomic(db, book, mutation):
    r = row("2026-01-01")
    h = HEADERS[:]
    if mutation == "outside":
        r[0] = r[0].replace(year=2025)
    if mutation == "formula":
        r[6] = "=10+1"
    if mutation == "currency":
        r[7] = "USD"
    if mutation == "missing_header":
        h[0] = "unknown"
    if mutation == "duplicate_header":
        h[1] = "날짜"
    p = book("2026-01-01~2026-01-31.xlsx", [r], headers=h)
    with pytest.raises(ValueError):
        import_workbook(db, p)
    assert db.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 0


def test_header_reordering_is_supported(db, book):
    p = book(
        "2026-01-01~2026-01-31.xlsx", [list(reversed(row("2026-01-01")))], headers=list(reversed(HEADERS))
    )
    import_workbook(db, p)
    assert db.execute("SELECT SUM(amount) FROM transactions").fetchone()[0] == -10


def test_snapshot_is_preserved_without_relying_on_formula_cache(db, book):
    p = book("2026-01-01~2026-01-31.xlsx", [row("2026-01-01")])
    import_workbook(db, p)
    assert db.execute("SELECT SUM(amount_won) FROM current_assets").fetchone()[0] == 400
    assert db.execute("SELECT SUM(balance_won) FROM current_loans").fetchone()[0] == 100
