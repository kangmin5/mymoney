from conftest import row

from mymoney.analysis import summarize
from mymoney.classification import Rule, classified_transactions, save_rule
from mymoney.importer import import_workbook


def test_salary_subcategory_is_income_and_total_inflow_includes_all_positive_amounts(db, book):
    import_workbook(
        db,
        book(
            "2026-01-01~2026-02-28.xlsx",
            [
                row("2026-01-02", 3000, "이체", "합성 회사"),
                row("2026-02-02", 4000, "이체", "합성 회사"),
                row("2026-02-03", 100, "이체", "내 계좌"),
                row("2026-02-04", 20, "지출", "환불"),
                row("2026-02-05", -500, "지출", "구매"),
            ],
        ),
    )
    rule = Rule(contains="합성 회사", direction="입금", category="근로소득", subcategory="급여")
    save_rule(db, rule)
    s = summarize(db)
    assert s["totals"]["income"] == 7000
    assert s["totals"]["total_inflow"] == 7120
    assert s["totals"]["transfers_in"] == 100
    assert s["totals"]["refunds"] == 20
    february = summarize(db, "2026-02-01", "2026-02-28")
    assert february["totals"]["income"] == 4000
    assert february["totals"]["total_inflow"] == 4120
    assert [(m["income"], m["total_inflow"]) for m in s["months"]] == [(3000, 3000), (4000, 4120)]
    # An explicitly selected transfer type must still take precedence over the salary label.
    rule.transaction_type = "이체"
    rule.id = 1
    save_rule(db, rule)
    assert summarize(db)["totals"]["income"] == 0


def test_salary_classification_counts_as_monthly_income_without_double_counting(db, book):
    import_workbook(
        db,
        book(
            "2026-01-01~2026-02-28.xlsx",
            [
                row("2026-01-02", 3000, "이체", "합성 회사"),
                row("2026-02-02", 4000, "수입", "합성 회사"),
                row("2026-02-03", 100, "이체", "다른 입금"),
                row("2026-02-04", 20, "지출", "환불"),
                row("2026-02-05", -500, "이체", "합성 회사"),
            ],
        ),
    )
    rule_id = save_rule(db, Rule(contains="합성 회사", direction="입금", category="급여"))
    result = summarize(db)
    assert result["totals"]["income"] == 7000
    assert result["totals"]["transfers_in"] == 100
    assert result["totals"]["transfers_out"] == 500
    assert result["totals"]["refunds"] == 20
    assert [month["income"] for month in result["months"]] == [3000, 4000]
    assert summarize(db, "2026-01-01", "2026-01-31")["totals"]["income"] == 3000
    salary = next(classified_transactions(db, "2026-01-01", "2026-01-31"))
    assert salary["transaction_type"] == "이체"
    with db:
        db.execute(
            "INSERT INTO classification_overrides(transaction_key, category) VALUES (?, ?)",
            (salary["key"], "내 계좌 이체"),
        )
    assert summarize(db)["totals"]["income"] == 4000
    with db:
        db.execute("DELETE FROM classification_overrides")
        db.execute("DELETE FROM classification_rules WHERE id=?", (rule_id,))
    assert summarize(db)["totals"]["income"] == 4000
    with db:
        db.execute(
            "INSERT INTO classification_overrides(transaction_key, category) VALUES (?, ?)",
            (salary["key"], "급여"),
        )
    assert summarize(db)["totals"]["income"] == 7000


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
        "total_inflow": 220,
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
