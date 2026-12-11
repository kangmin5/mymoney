"""Versioned SQLite storage. Raw rows are immutable; views select valid imports."""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .classification import SCHEMA as CLASSIFICATION_SCHEMA

SCHEMA_VERSION = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
 id INTEGER PRIMARY KEY, source_filename TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
 period_start TEXT NOT NULL, period_end TEXT NOT NULL, export_date TEXT NOT NULL,
 date_basis TEXT NOT NULL, imported_at TEXT NOT NULL, record_count INTEGER NOT NULL,
 CHECK(period_start<=period_end));
CREATE TABLE IF NOT EXISTS transaction_records (
 import_id INTEGER NOT NULL REFERENCES imports(id), source_row INTEGER NOT NULL,
 transaction_date TEXT NOT NULL, transaction_time TEXT, transaction_type TEXT NOT NULL,
 category TEXT, subcategory TEXT, description TEXT, amount INTEGER NOT NULL,
 currency TEXT NOT NULL, payment_method TEXT, memo TEXT, PRIMARY KEY(import_id,source_row));
CREATE INDEX IF NOT EXISTS transaction_date_idx ON transaction_records(transaction_date,import_id);
CREATE TABLE IF NOT EXISTS snapshot_cells (
 import_id INTEGER NOT NULL REFERENCES imports(id), sheet TEXT NOT NULL, cell TEXT NOT NULL,
 value_json TEXT NOT NULL, formula TEXT, PRIMARY KEY(import_id,sheet,cell));
CREATE TABLE IF NOT EXISTS asset_positions (
 import_id INTEGER NOT NULL REFERENCES imports(id), source_row INTEGER NOT NULL,
 category TEXT NOT NULL, product_name TEXT NOT NULL, amount_won INTEGER NOT NULL,
 PRIMARY KEY(import_id,source_row));
CREATE TABLE IF NOT EXISTS loan_positions (
 import_id INTEGER NOT NULL REFERENCES imports(id), source_row INTEGER NOT NULL,
 category TEXT, institution TEXT, product_name TEXT, original_principal_won INTEGER NOT NULL,
 balance_won INTEGER NOT NULL, annual_rate_percent REAL, opened_on TEXT, maturity_on TEXT,
 PRIMARY KEY(import_id,source_row));
CREATE TABLE IF NOT EXISTS investment_positions (
 import_id INTEGER NOT NULL REFERENCES imports(id), source_row INTEGER NOT NULL,
 category TEXT, institution TEXT, product_name TEXT, cost_won INTEGER NOT NULL,
 value_won INTEGER NOT NULL, return_percent REAL, PRIMARY KEY(import_id,source_row));
CREATE TABLE IF NOT EXISTS dataset_notes (name TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS device_jobs (
 id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 status TEXT NOT NULL, worker TEXT, lease TEXT, detail TEXT NOT NULL DEFAULT '');
"""


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(path):
    db = sqlite3.connect(str(path), timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    db = connect(path)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError("지원하지 않는 DB 버전입니다.")
        if version == SCHEMA_VERSION:
            return
        if existed and 0 < version < SCHEMA_VERSION:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            backup = path.with_name(path.name + ".backup-" + stamp)
            fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(backup)) as dest:
                db.backup(dest)
        db.execute("BEGIN IMMEDIATE")
        for sql in (SCHEMA + CLASSIFICATION_SCHEMA).split(";"):
            if sql.strip():
                db.execute(sql)
        for table, names in {
            "classification_rules": (
                "subcategory",
                "transaction_type",
                "match_category",
                "match_subcategory",
                "additional_description",
            ),
            "classification_overrides": ("subcategory", "transaction_type", "additional_description"),
        }.items():
            columns = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
            for name in names:
                if name not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")
        columns = {r[1] for r in db.execute("PRAGMA table_info(imports)")}
        for name, definition in {
            "exported_at": "TEXT",
            "time_precision": "TEXT NOT NULL DEFAULT 'inferred'",
            "status": "TEXT NOT NULL DEFAULT 'accepted'",
        }.items():
            if name not in columns:
                db.execute(f"ALTER TABLE imports ADD COLUMN {name} {definition}")
        db.execute(
            "UPDATE imports SET exported_at=export_date || 'T00:00:00+00:00' WHERE exported_at IS NULL"
        )
        db.execute("DROP VIEW IF EXISTS transactions")
        db.execute("""CREATE VIEW transactions AS SELECT t.* FROM transaction_records t
            WHERE t.import_id=(SELECT i.id FROM imports i WHERE i.status='accepted'
            AND t.transaction_date BETWEEN i.period_start AND i.period_end
            ORDER BY i.exported_at DESC,i.id DESC LIMIT 1)""")
        for name, table in [
            ("assets", "asset_positions"),
            ("loans", "loan_positions"),
            ("investments", "investment_positions"),
        ]:
            db.execute(f"DROP VIEW IF EXISTS current_{name}")
            db.execute(f"""CREATE VIEW current_{name} AS SELECT * FROM {table}
                WHERE import_id=(SELECT id FROM imports WHERE status='accepted'
                ORDER BY exported_at DESC,id DESC LIMIT 1)""")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.commit()
        os.chmod(path, 0o600)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def event(db, kind, detail):
    db.execute("INSERT INTO events(created_at,kind,detail) VALUES (?,?,?)", (now(), kind, detail))
