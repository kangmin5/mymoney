"""User classifications over immutable Banksalad transactions."""

import hashlib
import json
from collections import Counter
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Won = Annotated[int, Field(ge=1, le=10**15, strict=True)]
Subcategory = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
TransactionType = Literal["수입", "지출", "이체"]
TransactionKey = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}:[1-9][0-9]{0,8}$")]
AdditionalDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

SCHEMA = """
CREATE TABLE IF NOT EXISTS classification_rules (
 id INTEGER PRIMARY KEY AUTOINCREMENT, contains TEXT NOT NULL, direction TEXT NOT NULL,
 minimum INTEGER, maximum INTEGER, category TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS classification_overrides (
 transaction_key TEXT PRIMARY KEY, category TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transaction_notes (
 transaction_key TEXT PRIMARY KEY, note TEXT NOT NULL);
"""


class Rule(BaseModel):
    id: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None
    contains: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] = ""
    direction: Literal["입금", "출금"]
    minimum: Won | None = None
    maximum: Won | None = None
    category: Label
    subcategory: Subcategory | None = None
    transaction_type: TransactionType | None = None
    match_category: Label | None = None
    match_subcategory: Label | None = None
    additional_description: AdditionalDescription = ""

    @model_validator(mode="after")
    def validate_range(self):
        if not (self.contains or self.match_category or self.match_subcategory):
            raise ValueError("내용 포함 또는 원본 대분류·소분류 조건을 입력해 주세요.")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("최소 금액은 최대 금액 이하여야 합니다.")
        return self


class Override(BaseModel):
    key: TransactionKey
    category: Label | None
    subcategory: Subcategory | None = None
    transaction_type: TransactionType | None = None
    additional_description: AdditionalDescription | None = None


class TransactionNote(BaseModel):
    key: TransactionKey
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


def list_rules(db):
    return [dict(r) for r in db.execute("SELECT * FROM classification_rules ORDER BY id")]


def save_rule(db, rule):
    values = (
        rule.contains,
        rule.direction,
        rule.minimum,
        rule.maximum,
        rule.category,
        rule.subcategory,
        rule.transaction_type,
        rule.match_category,
        rule.match_subcategory,
        rule.additional_description,
    )
    with db:
        if rule.id is None:
            cursor = db.execute(
                """INSERT INTO classification_rules
                   (contains,direction,minimum,maximum,category,subcategory,transaction_type,
                    match_category,match_subcategory,additional_description)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                values,
            )
            return cursor.lastrowid
        cursor = db.execute(
            """UPDATE classification_rules SET contains=?,direction=?,minimum=?,maximum=?,category=?,
               subcategory=?,transaction_type=?,match_category=?,match_subcategory=?,additional_description=? WHERE id=?""",
            (*values, rule.id),
        )
        return rule.id if cursor.rowcount else None


def transaction_keys(rows):
    # Identical rows stay separate by their occurrence in the export.
    occurrences = Counter()
    for row in rows:
        identity = tuple(
            row[name]
            for name in (
                "transaction_date",
                "transaction_time",
                "transaction_type",
                "description",
                "amount",
                "currency",
                "payment_method",
                "memo",
            )
        )
        digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
        occurrences[digest] += 1
        yield f"{digest}:{occurrences[digest]}", row


def classified_transactions(db, start, end):
    rows = db.execute(
        "SELECT * FROM transactions WHERE transaction_date BETWEEN ? AND ? ORDER BY transaction_date, source_row",
        (start, end),
    )
    rules = list_rules(db)
    overrides = {r["transaction_key"]: dict(r) for r in db.execute("SELECT * FROM classification_overrides")}
    notes = dict(db.execute("SELECT transaction_key, note FROM transaction_notes"))
    for key, row in transaction_keys(rows):
        amount = row["amount"]
        direction = "입금" if amount > 0 else "출금" if amount < 0 else "변동 없음"
        matched_rule = None
        description = (row["description"] or "").casefold()
        for rule in rules:
            if (
                rule["direction"] == direction
                and rule["contains"].casefold() in description
                and (rule["minimum"] is None or abs(amount) >= rule["minimum"])
                and (rule["maximum"] is None or abs(amount) <= rule["maximum"])
                and (rule["match_category"] is None or rule["match_category"] == row["category"])
                and (rule["match_subcategory"] is None or rule["match_subcategory"] == row["subcategory"])
            ):
                matched_rule = rule
                break
        classification = overrides.get(key) or matched_rule
        source = "manual" if key in overrides else "rule" if matched_rule else None
        category = classification["category"] if classification else None
        subcategory = classification["subcategory"] if classification else None
        kind = classification["transaction_type"] if classification else None
        additional_description = (matched_rule["additional_description"] or "") if matched_rule else ""
        if key in overrides and overrides[key]["additional_description"] is not None:
            additional_description = overrides[key]["additional_description"]
        # Salary labels identify income when the user has left the transaction type automatic.
        if (
            kind is None
            and amount > 0
            and classification
            and (category in {"급여", "근로소득"} or classification["subcategory"] == "급여")
        ):
            kind = "수입"
        yield {
            **dict(row),
            "key": key,
            "direction": direction,
            "custom_category": category,
            "effective_category": category if category is not None else row["category"],
            "effective_subcategory": subcategory if subcategory is not None else row["subcategory"],
            "effective_transaction_type": kind or row["transaction_type"],
            "classification_source": source,
            "classification_rule_id": matched_rule["id"] if matched_rule else None,
            "additional_description": additional_description,
            "user_note": notes.get(key, ""),
        }
