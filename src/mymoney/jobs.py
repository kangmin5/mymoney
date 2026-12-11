"""At-most-once device claims. An interrupted claim is never silently replayed."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from .db import event, now

ACTIVE = ("queued", "claimed", "submitted", "waiting_mail")


def create_job(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        existing = db.execute(
            "SELECT * FROM device_jobs WHERE status IN (?,?,?,?) ORDER BY created_at DESC LIMIT 1", ACTIVE
        ).fetchone()
        if existing:
            db.commit()
            return {k: existing[k] for k in ("id", "status", "created_at")}
        job_id, created = uuid.uuid4().hex, now()
        db.execute(
            "INSERT INTO device_jobs(id,created_at,updated_at,status) VALUES (?,?,?,'queued')",
            (job_id, created, created),
        )
        event(db, "device_queued", job_id)
        db.commit()
        return {"id": job_id, "status": "queued", "created_at": created}
    except Exception:
        db.rollback()
        raise


def claim_job(db, worker):
    if not isinstance(worker, str) or not 1 <= len(worker) <= 80:
        raise ValueError("실행기 이름이 올바르지 않습니다.")
    db.execute("BEGIN IMMEDIATE")
    try:
        cutoff = (datetime.now(UTC) - timedelta(minutes=20)).isoformat(timespec="seconds")
        db.execute(
            "UPDATE device_jobs SET status='uncertain',detail='실행기 연결이 끊겨 내보내기 여부를 확인해야 합니다.',updated_at=? WHERE status='claimed' AND updated_at<?",
            (now(), cutoff),
        )
        job = db.execute(
            "SELECT * FROM device_jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if not job:
            db.commit()
            return None
        lease = secrets.token_urlsafe(24)
        db.execute(
            "UPDATE device_jobs SET status='claimed',worker=?,lease=?,updated_at=? WHERE id=?",
            (worker, lease, now(), job["id"]),
        )
        event(db, "device_claimed", job["id"])
        db.commit()
        return {"id": job["id"], "lease": lease, "created_at": job["created_at"]}
    except Exception:
        db.rollback()
        raise


def finish_job(db, job_id, lease, status):
    if status not in {"submitted", "needs_action", "uncertain", "failed"}:
        raise ValueError("허용되지 않은 작업 상태입니다.")
    with db:
        result = db.execute(
            "UPDATE device_jobs SET status=?,updated_at=? WHERE id=? AND lease=? AND status='claimed'",
            (status, now(), job_id, lease),
        )
        if result.rowcount:
            event(db, "device_" + status, job_id)
        return bool(result.rowcount)
