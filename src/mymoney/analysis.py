"""Deterministic financial aggregates; never infer missing income or balances."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .classification import classified_transactions

SEOUL = ZoneInfo("Asia/Seoul")


def asset_history(db, start, end):
    """Keep the last accepted snapshot in each Korean calendar month; missing values stay null."""
    monthly = {}
    for row in db.execute("""
        SELECT i.id AS import_id, i.exported_at, i.time_precision,
          (SELECT SUM(amount_won) FROM asset_positions a WHERE a.import_id=i.id) AS raw_assets,
          (SELECT SUM(balance_won) FROM loan_positions l WHERE l.import_id=i.id) AS debt
        FROM imports i WHERE i.status='accepted' ORDER BY i.exported_at,i.id
    """):
        point = dict(row)
        local_date = datetime.fromisoformat(row["exported_at"]).astimezone(SEOUL).date().isoformat()
        if start <= local_date <= end:
            point["date"] = local_date
            point["month"] = local_date[:7]
            monthly[point["month"]] = point
    if not monthly:
        return []
    first, last = min(monthly), max(monthly)
    year, month = map(int, first.split("-"))
    result = []
    while (key := f"{year:04}-{month:02}") <= last:
        result.append(
            monthly.get(
                key,
                {
                    "month": key,
                    "date": None,
                    "import_id": None,
                    "exported_at": None,
                    "time_precision": None,
                    "raw_assets": None,
                    "debt": None,
                },
            )
        )
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def dashboard_summary(db, today=None):
    today = today or datetime.now(SEOUL).date()
    start = today.replace(day=1).isoformat()
    end = today.replace(day=monthrange(today.year, today.month)[1]).isoformat()
    first_month = today.year * 12 + today.month - 1 - 11
    history_start = date(first_month // 12, first_month % 12 + 1, 1).isoformat()
    current = summarize(db, start, end)
    trend = summarize(db, history_start, end)
    recent = sorted(
        classified_transactions(db, start, end),
        key=lambda r: (r["transaction_date"], r["transaction_time"] or "", r["source_row"]),
        reverse=True,
    )[:5]
    return {
        "current_month": start[:7],
        "totals": current["totals"],
        "transaction_count": current["transaction_count"],
        "recent_transactions": recent,
        "months": trend["months"],
        "asset_history": asset_history(db, history_start, end),
        "assets": current["assets"],
        "as_of": current["as_of"],
        "warnings": current["warnings"],
    }


def empty_totals():
    return {
        "total_inflow": 0,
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
    rows = list(classified_transactions(db, start, end))
    totals, months, categories = empty_totals(), defaultdict(empty_totals), defaultdict(int)
    classifications = defaultdict(lambda: {"amount": 0, "count": 0})
    for r in rows:
        amount, kind = r["amount"], r["effective_transaction_type"]
        if amount > 0:
            totals["total_inflow"] += amount
            months[r["transaction_date"][:7]]["total_inflow"] += amount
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
            categories[r["effective_category"] or "미분류"] -= amount
        if r["custom_category"]:
            item = classifications[
                r["direction"], kind, r["custom_category"], r["effective_subcategory"] or ""
            ]
            item["amount"] += abs(amount)
            item["count"] += 1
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
        "classifications": [
            {
                "direction": direction,
                "transaction_type": kind,
                "category": category,
                "subcategory": subcategory,
                **values,
            }
            for (direction, kind, category, subcategory), values in sorted(classifications.items())
        ],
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
