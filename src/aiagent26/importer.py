"""Strict workbook ingestion with immutable imports and interval replacement."""

import hashlib
import json
import re
import zipfile
from collections import Counter
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from .db import event, now

HEADERS = ["날짜", "시간", "타입", "대분류", "소분류", "내용", "금액", "화폐", "결제수단", "메모"]
PERIOD = re.compile(r"(\d{4}-\d{2}-\d{2})~(\d{4}-\d{2}-\d{2})\.xlsx$")


def day(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        raise ValueError("날짜 형식이 올바르지 않습니다.") from None


def won(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("금액은 정수 KRW여야 합니다.")
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n != n.to_integral_value() or abs(n) > 10**15:
            raise ValueError
        return int(n)
    except (ValueError, InvalidOperation):
        raise ValueError("금액은 유한한 정수 KRW여야 합니다.") from None


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("내보내기 시각에는 시간대가 필요합니다.")
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def read_workbook(path, period=None):
    p = Path(path)
    data = p.read_bytes()
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("엑셀 파일이 10MB 제한을 넘었습니다.")
    match = PERIOD.search(p.name)
    if period is None:
        if not match:
            raise ValueError("이름을 바꾼 파일은 시작일과 종료일을 지정해야 합니다.")
        period = match.groups()
    start, end = map(day, period)
    if start > end:
        raise ValueError("시작일이 종료일보다 늦습니다.")
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ValueError("엑셀 내부 데이터가 크기 제한을 넘었습니다.")
        w = load_workbook(BytesIO(data), data_only=False, keep_links=False)
    except (zipfile.BadZipFile, KeyError, OSError):
        raise ValueError("읽을 수 없는 엑셀 파일입니다.") from None
    try:
        if "가계부 내역" not in w:
            raise ValueError("가계부 내역 시트가 없습니다.")
        s = w["가계부 내역"]
        if s.max_row > 50001 or s.max_column > 100:
            raise ValueError("허용한 행·열 수를 넘었습니다.")
        labels = [c.value for c in s[1]]
        if any(labels.count(h) != 1 for h in HEADERS):
            raise ValueError("필수 헤더가 누락되었거나 중복되었습니다.")
        indices = [labels.index(h) for h in HEADERS]
        rows = []
        for rowno, raw in enumerate(s.iter_rows(min_row=2, values_only=True), 2):
            if all(x is None for x in raw):
                continue
            values = [raw[i] for i in indices]
            d, t, kind, cat, sub, desc, amount, currency, method, memo = values
            d = day(d)
            if not start <= d <= end:
                raise ValueError(f"{rowno}행 날짜가 내보내기 범위를 벗어났습니다.")
            if kind not in {"수입", "지출", "이체"} or currency != "KRW":
                raise ValueError(f"{rowno}행 거래 유형 또는 통화를 지원하지 않습니다.")
            if t is not None:
                try:
                    t = time.fromisoformat(str(t)).isoformat()
                except ValueError:
                    raise ValueError(f"{rowno}행 시간 형식이 올바르지 않습니다.") from None
            text = [cat, sub, desc, method, memo]
            if any(v is not None and (not isinstance(v, str) or len(v) > 2000) for v in text):
                raise ValueError(f"{rowno}행 텍스트 형식이 올바르지 않습니다.")
            rows.append((rowno, d, t, kind, cat, sub, desc, won(amount), currency, method, memo))
        snapshots = parse_snapshots(w)
        return data, start, end, rows, snapshots
    finally:
        w.close()


def parse_snapshots(workbook):
    result = {"assets": [], "loans": [], "investments": [], "cells": []}
    if "뱅샐현황" not in workbook:
        return result
    s = workbook["뱅샐현황"]
    if s.max_row > 10000 or s.max_column > 100:
        raise ValueError("자산 시트가 허용 범위를 넘었습니다.")
    mode = None
    category = None
    for row in s.iter_rows():
        n = row[0].row
        b = s.cell(n, 2).value
        if isinstance(b, str) and "3.재무현황" in b:
            mode = "asset_header"
        elif isinstance(b, str) and "4.보험현황" in b:
            mode = "insurance"
        elif isinstance(b, str) and "5.투자현황" in b:
            mode = "investment_header"
        elif isinstance(b, str) and "6.대출현황" in b:
            mode = "loan_header"
        if mode:
            for c in row:
                if c.value is not None:
                    formula = c.value if c.data_type == "f" else None
                    result["cells"].append(
                        (
                            s.title,
                            c.coordinate,
                            json.dumps(None if formula else c.value, ensure_ascii=False, default=str),
                            formula,
                        )
                    )
        if mode == "asset_header" and b == "항목" and s.cell(n, 5).value == "금액":
            mode = "assets"
            continue
        if mode == "investment_header" and s.cell(n, 7).value == "평가금액":
            mode = "investments"
            continue
        if mode == "loan_header" and s.cell(n, 7).value == "대출잔액":
            mode = "loans"
            continue
        if b in {"총계", "총자산"}:
            mode = "totals"
        if mode == "assets":
            category = b or category
            product, amount = s.cell(n, 3).value, s.cell(n, 5).value
            if product is not None:
                result["assets"].append((n, category or "미분류", str(product), won(amount)))
        elif mode == "investments" and s.cell(n, 4).value:
            result["investments"].append(
                (
                    n,
                    b,
                    s.cell(n, 3).value,
                    s.cell(n, 4).value,
                    won(s.cell(n, 6).value),
                    won(s.cell(n, 7).value),
                    s.cell(n, 8).value,
                )
            )
        elif mode == "loans" and s.cell(n, 4).value:
            opened, maturity = s.cell(n, 9).value, s.cell(n, 10).value
            result["loans"].append(
                (
                    n,
                    b,
                    s.cell(n, 3).value,
                    s.cell(n, 4).value,
                    won(s.cell(n, 6).value),
                    won(s.cell(n, 7).value),
                    s.cell(n, 8).value,
                    day(opened) if opened else None,
                    day(maturity) if maturity else None,
                )
            )
    return result


def import_workbook(db, path, exported_at=None, period=None, accept_review=False):
    data, start, end, rows, snapshots = read_workbook(path, period)
    digest = hashlib.sha256(data).hexdigest()
    explicit = exported_at is not None
    exported = timestamp(exported_at) if explicit else end + "T00:00:00+00:00"
    db.execute("BEGIN IMMEDIATE")
    try:
        duplicate = db.execute("SELECT id FROM imports WHERE sha256=?", (digest,)).fetchone()
        if duplicate:
            db.rollback()
            return {"status": "duplicate", "import_id": duplicate[0]}
        old = db.execute(
            "SELECT * FROM transactions WHERE transaction_date BETWEEN ? AND ?", (start, end)
        ).fetchall()
        reasons = []
        if not rows:
            reasons.append("빈 내보내기 파일입니다.")
        if old:
            old_end = max(r["transaction_date"] for r in old)
            overlap = [r for r in rows if r[1] <= old_end]
            if len(old) >= 5 and len(overlap) < len(old) * 0.7:
                reasons.append("겹치는 기간의 거래가 30% 이상 감소했습니다.")
            old_values = Counter(tuple(r)[2:] for r in old)
            new_values = Counter(r[1:] for r in overlap)
            same_time = db.execute(
                "SELECT 1 FROM imports WHERE status='accepted' AND exported_at=?", (exported,)
            ).fetchone()
            if (not explicit or same_time) and old_values != new_values:
                reasons.append("최신성 확인이 필요한 변경입니다. 실제 내보내기 시각을 확인해 주세요.")
        if reasons and not accept_review:
            event(
                db, "import_review", json.dumps({"reasons": reasons, "rows": len(rows)}, ensure_ascii=False)
            )
            db.commit()
            return {"status": "review_required", "reasons": reasons, "rows": len(rows)}
        cur = db.execute(
            """INSERT INTO imports(source_filename,sha256,period_start,period_end,export_date,
            date_basis,imported_at,record_count,exported_at,time_precision,status) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                Path(path).name,
                digest,
                start,
                end,
                exported[:10],
                "explicit period" if period else "filename period",
                now(),
                len(rows),
                exported,
                "explicit" if explicit else "inferred",
                "accepted",
            ),
        )
        iid = cur.lastrowid
        db.executemany(
            "INSERT INTO transaction_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [(iid, *r) for r in rows]
        )
        for key, table, count in [
            ("assets", "asset_positions", 5),
            ("loans", "loan_positions", 10),
            ("investments", "investment_positions", 8),
            ("cells", "snapshot_cells", 5),
        ]:
            db.executemany(
                f"INSERT INTO {table} VALUES ({','.join('?' * count)})", [(iid, *r) for r in snapshots[key]]
            )
        active = db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        result = {
            "status": "accepted",
            "import_id": iid,
            "rows": len(rows),
            "active_rows": active,
            "period": [start, end],
            "exported_at": exported,
            "time_precision": "explicit" if explicit else "inferred",
        }
        event(db, "import", json.dumps(result))
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
