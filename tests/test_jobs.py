from aiagent26.jobs import claim_job, create_job, finish_job


def test_only_one_active_job_and_one_claim(db):
    a = create_job(db)
    assert create_job(db)["id"] == a["id"]
    claimed = claim_job(db, "mac")
    assert claimed["id"] == a["id"]
    assert claim_job(db, "second-mac") is None
    assert db.execute("SELECT status FROM device_jobs").fetchone()[0] == "claimed"


def test_wrong_lease_cannot_complete_job(db):
    job = create_job(db)
    claim = claim_job(db, "mac")
    assert not finish_job(db, job["id"], "wrong", "submitted")
    assert finish_job(db, job["id"], claim["lease"], "submitted")
    assert not finish_job(db, job["id"], claim["lease"], "submitted")


def test_expired_claim_is_not_replayed(db):
    create_job(db)
    claim_job(db, "mac")
    with db:
        db.execute("UPDATE device_jobs SET updated_at='2000-01-01T00:00:00+00:00'")
    assert claim_job(db, "mac") is None
    assert db.execute("SELECT status FROM device_jobs").fetchone()[0] == "uncertain"
