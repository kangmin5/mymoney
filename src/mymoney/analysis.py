"""Deterministic financial aggregates; never infer missing income or balances."""

from collections import defaultdict
from datetime import date


def empty_totals():
    return {
        "income": 0,
        "gross_expense": 0,
        "refunds": 0,
        "net_expense": 0,
        "transfers_in": 0,
        "transfers_out": 0,
    }


def date_bounds(start, end):
    def normalize(value):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다.")
        return value

    try:
        start = normalize(start) if start is not None else "0001-01-01"
        end = normalize(end) if end is not None else "9999-12-31"
    except ValueError:
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다.") from None
    if start > end:
        raise ValueError("조회 시작일이 종료일보다 늦습니다.")
    return start, end


def summarize(db, start=None, end=None, include_details=False):
    start, end = date_bounds(start, end)
    rows = db.execute(
        "SELECT * FROM transactions WHERE transaction_date BETWEEN ? AND ? ORDER BY transaction_date",
        (start, end),
    ).fetchall()
    totals, months, categories = empty_totals(), defaultdict(empty_totals), defaultdict(int)
    for r in rows:
        amount, kind = r["amount"], r["transaction_type"]
        key = (
            "income"
            if kind == "수입"
            else ("refunds" if amount >= 0 else "gross_expense")
            if kind == "지출"
            else ("transfers_in" if amount >= 0 else "transfers_out")
        )
        value = amount if key in {"income", "refunds", "transfers_in"} else -amount
        totals[key] += value
        months[r["transaction_date"][:7]][key] += value
        if kind == "지출":
            categories[r["category"] or "미분류"] -= amount
    for item in [totals, *months.values()]:
        item["net_expense"] = item["gross_expense"] - item["refunds"]
    latest = db.execute(
        "SELECT id,exported_at,time_precision FROM imports WHERE status='accepted' ORDER BY exported_at DESC,id DESC LIMIT 1"
    ).fetchone()
    positions = [dict(r) for r in db.execute("SELECT * FROM current_assets")]
    loans = [dict(r) for r in db.execute("SELECT * FROM current_loans")]
    investments = [dict(r) for r in db.execute("SELECT * FROM current_investments")]
    assets = {
        "raw_assets": sum(r["amount_won"] for r in positions) if positions else None,
        "positive_assets": sum(max(0, r["amount_won"]) for r in positions) if positions else None,
        "debt": sum(r["balance_won"] for r in loans) if loans else None,
        "investment_cost": sum(r["cost_won"] for r in investments) if investments else None,
        "investment_value": sum(r["value_won"] for r in investments) if investments else None,
        "investment_pl": sum(r["value_won"] - r["cost_won"] for r in investments) if investments else None,
        "net_assets_confirmed": None,
    }
    warnings = [
        {
            "code": "income_incomplete",
            "message": "수입 자료의 완전성이 확인되지 않아 저축률·실제 적자를 확정하지 않습니다.",
        },
        {
            "code": "expense_basis",
            "message": "지출 분류에는 투자·보험·대출상환이 섞일 수 있습니다. 이체와 카드대금은 소비 합계에 더하지 않습니다.",
        },
    ]
    duplicates = [
        r
        for r in positions
        if r["amount_won"] < 0 and any(-r["amount_won"] == loan["balance_won"] for loan in loans)
    ]
    if duplicates:
        warnings.append(
            {
                "code": "overdraft_duplicate",
                "message": "음수 자산과 같은 금액의 대출이 있어 중복 후보입니다. 계좌 연결 확인 전 순자산을 확정하지 않습니다.",
            }
        )
    if not positions:
        warnings.append(
            {
                "code": "snapshot_missing",
                "message": "최신 자산 스냅샷이 없습니다. 자산을 0원으로 해석하지 마세요.",
            }
        )
    if latest and latest["time_precision"] == "inferred":
        warnings.append(
            {
                "code": "inferred_timestamp",
                "message": "자료 기준일은 파일 정보로 추정했습니다. 실제 내보내기 시각과 다를 수 있습니다.",
            }
        )
    if assets["raw_assets"] is not None and assets["debt"] is not None:
        assets["net_assets_raw"] = assets["raw_assets"] - assets["debt"]
        if not duplicates:
            assets["net_assets_confirmed"] = assets["net_assets_raw"]
    result = {
        "transaction_count": len(rows),
        "period": [rows[0]["transaction_date"], rows[-1]["transaction_date"]] if rows else None,
        "as_of": latest["exported_at"] if latest else None,
        "totals": totals,
        "months": [{"month": k, **v} for k, v in sorted(months.items())],
        "categories": [
            {"category": k, "amount": v} for k, v in sorted(categories.items(), key=lambda x: -x[1])
        ],
        "assets": assets,
        "warnings": warnings,
        "savings_rate": None,
        "provenance": {
            "source": "transactions / current_assets / current_loans / current_investments",
            "latest_import_id": latest["id"] if latest else None,
        },
    }
    if include_details:
        result["positions"] = positions
        result["loans"] = loans
        result["investments"] = investments
    return result
