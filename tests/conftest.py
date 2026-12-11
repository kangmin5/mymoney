from datetime import datetime

import pytest
from openpyxl import Workbook

HEADERS = ["날짜", "시간", "타입", "대분류", "소분류", "내용", "금액", "화폐", "결제수단", "메모"]


@pytest.fixture
def book(tmp_path):
    def make(name, rows, headers=None, snapshots=True):
        w = Workbook()
        s = w.active
        s.title = "가계부 내역"
        s.append(headers or HEADERS)
        for row in rows:
            s.append(row)
        if snapshots:
            s = w.create_sheet("뱅샐현황")
            for cell, value in {
                "B38": "3.재무현황",
                "B41": "항목",
                "C41": "상품명",
                "E41": "금액",
                "F41": "항목",
                "G41": "상품명",
                "I41": "금액",
                "B42": "자유입출금 자산",
                "C42": "합성 통장",
                "E42": -100,
                "F42": "대출",
                "G42": "합성 대출",
                "I42": 100,
                "B43": "투자성 자산",
                "C43": "합성 주식",
                "E43": 500,
                "B75": "총자산",
                "E75": "=SUM(E42:E74)",
                "F75": "총부채",
                "B89": "5.투자현황",
                "B91": "투자상품종류",
                "C91": "금융사",
                "D91": "상품명",
                "F91": "투자원금",
                "G91": "평가금액",
                "H91": "수익률",
                "B92": "주식",
                "C92": "합성 기관",
                "D92": "합성 주식",
                "F92": 600,
                "G92": 500,
                "H92": -16.6667,
                "B96": "총계",
                "B99": "6.대출현황",
                "B101": "대출종류",
                "C101": "금융사",
                "D101": "상품명",
                "F101": "대출원금",
                "G101": "대출잔액",
                "H101": "대출금리",
                "I101": "대출신규일",
                "J101": "대출만기일",
                "B102": "은행 대출",
                "C102": "합성 기관",
                "D102": "합성 대출",
                "F102": 100,
                "G102": 100,
                "H102": 5,
                "I102": "2025-01-01",
                "J102": "2027-01-01",
                "B106": "총계",
            }.items():
                s[cell] = value
        p = tmp_path / name
        w.save(p)
        return p

    return make


def row(day, amount=-10, kind="지출", description="합성 거래"):
    return [
        datetime.fromisoformat(day),
        "12:00:00",
        kind,
        "생활",
        "기타",
        description,
        amount,
        "KRW",
        "합성 카드",
        None,
    ]


@pytest.fixture
def db(tmp_path):
    from aiagent26.db import connect, initialize

    p = tmp_path / "test.sqlite3"
    initialize(p)
    c = connect(p)
    yield c
    c.close()
