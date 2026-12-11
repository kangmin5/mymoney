"""Deterministic, wholly synthetic household data. Never reads or overwrites personal files."""

import hashlib
import json
import os
import random
import sqlite3
from calendar import monthrange
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from .classification import Rule, classified_transactions, save_rule
from .db import connect, initialize

BANK = "가상 생활통장"
CARDS = ("가상 패밀리카드", "가상 데일리카드")
BROKER = "가상 투자계좌"
DEMO_PATH = Path("data/demo/banksalad-demo.sqlite3")


def demo_persona(path):
    path = Path(path).resolve()
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT description FROM dataset_notes WHERE name='demo_persona'").fetchone()
        return json.loads(row[0]) if row else None


def _months(start, end):
    current = start.replace(day=1)
    while current <= end:
        yield current
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)


def _transactions(start, end, seed):
    rng = random.Random(seed)
    first = start.replace(day=1) - timedelta(days=1)
    prelude = first.replace(day=1)
    rows = []

    def add(day, amount, kind, category, subcategory, description, method=BANK):
        if prelude <= day <= end:
            rows.append(
                {
                    "transaction_date": day.isoformat(),
                    "transaction_time": f"{rng.randrange(8, 22):02}:{rng.randrange(60):02}:00",
                    "transaction_type": kind,
                    "category": category,
                    "subcategory": subcategory,
                    "description": description,
                    "amount": amount,
                    "currency": "KRW",
                    "payment_method": method,
                    "memo": "가상 생성 거래",
                }
            )

    def card(day, amount, category, subcategory, description, method=CARDS[0]):
        add(day, -amount, "지출", category, subcategory, description, method)

    day = prelude
    while day <= end:
        if day.weekday() < 5:
            card(day, rng.randrange(105, 181) * 100, "식비", "직장 점심", "가상 담소식당", CARDS[1])
            if rng.random() < 0.8:
                card(day, rng.randrange(35, 66) * 100, "식비", "커피", "가상 늘봄커피", CARDS[1])
            card(day, rng.randrange(30, 61) * 100, "교통", "대중교통", "가상 수도권 교통", CARDS[1])
        if day.weekday() in (1, 4, 6):
            card(day, rng.randrange(350, 1051) * 100, "생활비", "장보기", "가상 푸른마켓")
        if rng.random() < 0.28:
            card(day, rng.randrange(45, 221) * 100, "생활비", "편의점", "가상 동네편의점", CARDS[1])
        if day.day in (8, 22):
            card(day, rng.randrange(650, 901) * 100, "교통", "주유", "가상 서울주유소")
        if day.day in (6, 19):
            card(day, rng.randrange(500, 1501) * 100, "쇼핑", "온라인 구매", "가상 가온온라인몰")
        if day.day in (12, 26):
            card(day, rng.randrange(650, 1401) * 100, "식비", "가족 외식", "가상 가족식당")
        if rng.random() < 0.07:
            card(day, rng.randrange(70, 651) * 100, "의료", "진료·약국", "가상 온가족의원")
        day += timedelta(days=1)

    for month in _months(prelude, end):
        at = lambda number, month=month: month.replace(day=number)
        add(at(25), 7_900_000, "이체", "미분류", "미분류", "가상 한빛테크 급여")
        if month.month in (6, 12):
            add(at(25), 11_400_000, "수입", "근로소득", "성과급", "가상 한빛테크 성과급")
        add(at(18), 450_000, "수입", "금융소득", "예금 이자", "가상 정기예금 이자")
        for number, amount, category, subcategory, description in [
            (2, 950_000, "미분류", "미분류", "가상 고등 수학영어학원"),
            (3, 650_000, "미분류", "미분류", "가상 중등 수학영어학원"),
            (5, 140_000, "교육", "급식·학교활동", "가상 고등 학교활동비"),
            (5, 100_000, "교육", "급식·학교활동", "가상 중등 학교활동비"),
            (1, 150_000, "미분류", "미분류", "가상 첫째 자녀 용돈"),
            (1, 100_000, "미분류", "미분류", "가상 둘째 자녀 용돈"),
            (7, 320_000, "주거", "관리비", "가상 아파트 관리비"),
            (
                9,
                170_000 if month.month in (1, 2, 7, 8, 12) else 110_000,
                "주거",
                "공과금",
                "가상 전기·가스·수도",
            ),
            (11, 185_000, "통신", "가족 통신비", "가상 가족 통신·인터넷"),
            (13, 330_000, "보험", "가족 보장보험", "가상 가족 보험료"),
            (16, 300_000, "가족", "부모님 지원", "가상 부모님 생활비"),
        ]:
            kind = "이체" if category == "미분류" else "지출"
            add(at(number), -amount, kind, category, subcategory, description)
        months_elapsed = max(0, (month.year - start.year) * 12 + month.month - start.month)
        add(
            at(20),
            -(1_050_000 - 2100 * months_elapsed),
            "지출",
            "금융",
            "주택대출 이자",
            "가상 주택대출 이자",
        )
        add(at(20), -600_000, "이체", "자산 이동", "대출 원금", "가상 주택대출 원금")
        add(at(27), -1_000_000, "이체", "자산 이동", "투자 납입", "가상 투자계좌 입금")
        add(at(27), 1_000_000, "이체", "자산 이동", "투자 납입", "가상 생활통장 이체", BROKER)
        card(at(10), 39_900, "문화", "정기 구독", "가상 영상·음악 구독")
        if month.month in (2, 5, 8, 11):
            card(at(17), 185_000, "교육", "교재·문제집", "가상 고등 한길서점")
            card(at(17), 125_000, "교육", "교재·문제집", "가상 중등 한길서점")
        if month.month in (2, 9):
            add(at(14), -700_000, "지출", "가족", "명절 경조사", "가상 명절 가족 선물·경조사")
        if month.month in (7, 9):
            add(at(23), -650_000, "지출", "세금", "재산세", "가상 주택 재산세")
        if month.month == 3:
            card(at(4), 450_000, "교육", "교복·학교 준비", "가상 고등 신학기 준비")
            card(at(4), 320_000, "교육", "교복·학교 준비", "가상 중등 신학기 준비")
        if month.month == 8:
            card(at(3), 1_850_000, "여행", "가족 휴가", "가상 가족 여름휴가")
        if month.month == 10:
            card(at(21), 1_150_000, "쇼핑", "가전·전자기기", "가상 가족 노트북 구입")
        # Match a real charge and refund it: refunds reduce expense instead of becoming income.
        purchase = next(
            (
                r
                for r in rows
                if r["transaction_date"] == at(19).isoformat() and r["description"] == "가상 가온온라인몰"
            ),
            None,
        )
        if purchase and month.month in (2, 6, 10):
            add(
                at(24), -purchase["amount"], "지출", "쇼핑", "온라인 구매", "가상 가온온라인몰 취소", CARDS[0]
            )

    # Pay the previous calendar month's card charges. Both sides are transfers.
    for month in _months(prelude, end):
        previous = (month - timedelta(days=1)).strftime("%Y-%m")
        for method in CARDS:
            bill = -sum(
                r["amount"]
                for r in rows
                if r["transaction_date"].startswith(previous)
                and r["payment_method"] == method
                and r["transaction_type"] == "지출"
            )
            if bill > 0:
                add(month.replace(day=15), -bill, "이체", "자산 이동", "카드대금", method + " 카드대금", BANK)
                add(
                    month.replace(day=15),
                    bill,
                    "이체",
                    "자산 이동",
                    "카드대금",
                    "가상 생활통장 카드대금",
                    method,
                )
    return sorted(
        rows, key=lambda r: (r["transaction_date"], r["transaction_time"], r["description"], r["amount"])
    )


def create_demo(path, start=date(2025, 12, 12), end=date(2026, 12, 11), seed=1500):
    """Create one new, private demo DB. Existing files are always refused."""
    path = Path(path)
    if (end - start).days != 364:
        raise ValueError("가상 데이터 기간은 종료일을 포함한 365일이어야 합니다.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("대상 파일이 이미 존재합니다. 새 데모 DB 경로를 지정해 주세요.") from None
    os.close(fd)
    try:
        initialize(path)
        all_rows = _transactions(start, end, seed)
        rows = [r for r in all_rows if start.isoformat() <= r["transaction_date"] <= end.isoformat()]
        duration = (end - start).days + 1

        def state(day):
            progress = ((day - start).days + 1) / duration
            past = [r for r in rows if r["transaction_date"] <= day.isoformat()]
            loan = 300_000_000 + sum(r["amount"] for r in past if r["description"] == "가상 주택대출 원금")
            contributions = -sum(r["amount"] for r in past if r["description"] == "가상 투자계좌 입금")
            cards = {
                card: max(
                    0,
                    -sum(
                        r["amount"]
                        for r in all_rows
                        if r["transaction_date"] <= day.isoformat() and r["payment_method"] == card
                    ),
                )
                for card in CARDS
            }
            return {
                "home": 1_210_000_000 + round(40_000_000 * progress),
                "investments": 180_000_000 + contributions + round(18_000_000 * progress),
                "investment_cost": 180_000_000 + contributions,
                "loan": loan,
                "cards": cards,
                "bank_movement": sum(r["amount"] for r in past if r["payment_method"] == BANK),
            }

        last = state(end)
        final_cash = (
            1_500_000_000
            - last["home"]
            - last["investments"]
            - 200_000_000
            + last["loan"]
            + sum(last["cards"].values())
        )
        opening_cash = final_cash - last["bank_movement"]
        info = {
            "synthetic": True,
            "persona": "서울 거주 40대 후반 부장 · 외벌이 4인 가구",
            "children": ["고등학생", "중학생"],
            "annual_gross_salary": 150_000_000,
            "annual_net_salary": 117_600_000,
            "illustrative_withholding": 32_400_000,
            "target_net_assets": 1_500_000_000,
            "period": [start.isoformat(), end.isoformat()],
            "seed": seed,
            "opening_cash": opening_cash,
            "opening_mortgage": 300_000_000,
            "opening_card_liabilities": state(start - timedelta(days=1))["cards"],
            "source": "모든 거래·상호·금액은 합성. 개인 데이터는 읽거나 복사하지 않음.",
            "payroll_assumption": "세전 기본급 1.2억 + 성과급 0.3억. 세후 입금은 월 790만원 + 성과급 1140만원 2회. 실제 세금 계산이 아닌 가상 설정.",
            "asset_assumption": "주택 시가 12.1억→12.5억, 예금 2억, 투자자산 시가 1.8억→2.1억(납입 포함). 주택대출·카드 미결제액을 부채로 포함.",
            "card_assumption": "카드 사용은 지출, 다음 달 15일 카드대금 납부는 이체. 최초 카드 미결제액은 이전 달 가상 내역에서 이월.",
        }
        with closing(connect(path)) as db, db:
            for month in _months(start, end):
                low = max(start, month)
                high = min(end, month.replace(day=monthrange(month.year, month.month)[1]))
                selected = [r for r in rows if low.isoformat() <= r["transaction_date"] <= high.isoformat()]
                asof = high.isoformat() + "T14:59:00+00:00"
                digest = hashlib.sha256(
                    json.dumps(selected, ensure_ascii=False, sort_keys=True).encode()
                ).hexdigest()
                cursor = db.execute(
                    """INSERT INTO imports(source_filename,sha256,period_start,period_end,export_date,date_basis,
                    imported_at,record_count,exported_at,time_precision,status) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f"synthetic-{month:%Y-%m}",
                        digest,
                        low.isoformat(),
                        high.isoformat(),
                        high.isoformat(),
                        "synthetic",
                        asof,
                        len(selected),
                        asof,
                        "explicit",
                        "accepted",
                    ),
                )
                iid = cursor.lastrowid
                for index, r in enumerate(selected, 2):
                    db.execute(
                        "INSERT INTO transaction_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (iid, index, *r.values()),
                    )
                snapshot = state(high)
                cash = opening_cash + snapshot["bank_movement"]
                if cash < 0:
                    raise ValueError("가상 생활통장 잔액 검증에 실패했습니다.")
                assets = [
                    ("부동산", "가상 서울 자가 아파트", snapshot["home"]),
                    ("예금", "가상 정기예금", 200_000_000),
                    ("입출금", BANK, cash),
                    ("투자", BROKER, snapshot["investments"]),
                ]
                db.executemany(
                    "INSERT INTO asset_positions VALUES (?,?,?,?,?)",
                    [(iid, n, *a) for n, a in enumerate(assets, 1)],
                )
                loans = [
                    (
                        "주택담보대출",
                        "가상은행",
                        "가상 주택대출",
                        300_000_000,
                        snapshot["loan"],
                        4.2,
                        start.isoformat(),
                        "2045-12-20",
                    )
                ]
                loans += [
                    ("카드 미결제액", "가상카드", card, amount, amount, 0, None, None)
                    for card, amount in snapshot["cards"].items()
                ]
                db.executemany(
                    "INSERT INTO loan_positions VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(iid, n, *l) for n, l in enumerate(loans, 1)],
                )
                for n, (name, ratio) in enumerate(
                    (("가상 글로벌 분산 ETF", 0.6), ("가상 국내 분산 ETF", 0.4)), 1
                ):
                    cost = round(snapshot["investment_cost"] * ratio)
                    value = round(snapshot["investments"] * ratio)
                    db.execute(
                        "INSERT INTO investment_positions VALUES (?,?,?,?,?,?,?,?)",
                        (iid, n, "ETF", "가상증권", name, cost, value, (value / cost - 1) * 100),
                    )
            db.execute(
                "INSERT INTO dataset_notes VALUES (?,?)",
                ("demo_persona", json.dumps(info, ensure_ascii=False)),
            )
        with closing(connect(path)) as db:
            for contains, direction, category, subcategory, kind, detail in [
                ("한빛테크 급여", "입금", "근로소득", "급여", "수입", "가상 세후 정기급여"),
                ("고등 수학영어학원", "출금", "교육", "고등학생 학원비", "지출", "첫째 고등학생 교육비"),
                ("중등 수학영어학원", "출금", "교육", "중학생 학원비", "지출", "둘째 중학생 교육비"),
                ("자녀 용돈", "출금", "자녀", "용돈", "지출", "두 자녀의 월 용돈"),
            ]:
                save_rule(
                    db,
                    Rule(
                        contains=contains,
                        direction=direction,
                        category=category,
                        subcategory=subcategory,
                        transaction_type=kind,
                        additional_description=detail,
                    ),
                )
            with db:
                noted = set()
                for item in classified_transactions(db, start.isoformat(), end.isoformat()):
                    month = item["transaction_date"][:7]
                    if month not in noted and "고등 수학" in item["description"]:
                        db.execute(
                            "INSERT INTO transaction_notes VALUES (?,?)",
                            (item["key"], "가상 메모: 첫째 수학·영어 학원비, 납부 확인"),
                        )
                        noted.add(month)
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return {
            "status": "created",
            "database": str(path.resolve()),
            "transactions": len(rows),
            "persona": info,
        }
    except Exception:
        path.unlink(missing_ok=True)
        raise
