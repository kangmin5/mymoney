"""Private dashboard, reached through an authenticated SSH tunnel."""

import hmac
import json
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .analysis import date_bounds, summarize
from .db import connect, event, initialize, now
from .jobs import claim_job, create_job, finish_job
from .mail import GmailReader, collect_latest


def create_app(settings):
    initialize(settings.db_path)
    worker_token, browser_token = settings.worker_token(), secrets.token_urlsafe(32)
    app = FastAPI(title="MyMoney", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    base = Path(__file__).parent
    app.mount("/static", StaticFiles(directory=base / "static"), name="static")
    templates = Jinja2Templates(directory=base / "templates")
    collection_lock = threading.Lock()

    @contextmanager
    def database():
        db = connect(settings.db_path)
        try:
            yield db
        finally:
            db.close()

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def browser(request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "다른 출처의 요청은 허용하지 않습니다.")
        if request.headers.get("X-Aiagent-Request") != "browser" or not hmac.compare_digest(
            request.cookies.get("aiagent-session", ""), browser_token
        ):
            raise HTTPException(403, "대시보드에서 실행해 주세요.")

    def worker(request):
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, "Bearer " + worker_token):
            raise HTTPException(401, "실행기 인증이 필요합니다.")

    def collect(job_id=None):
        if not collection_lock.acquire(blocking=False):
            return
        try:
            with database() as db:
                if not settings.google_token or not settings.secret("zip-password"):
                    if job_id:
                        with db:
                            db.execute(
                                "UPDATE device_jobs SET status='needs_action',detail='Gmail 연결과 ZIP 암호를 설정해 주세요.',updated_at=? WHERE id=?",
                                (now(), job_id),
                            )
                    with db:
                        event(db, "collection_setup", "Gmail 연결과 ZIP 암호를 설정해 주세요.")
                    return
                reader = GmailReader(settings.google_token, settings.account)
                try:
                    after = None
                    if job_id:
                        after = db.execute(
                            "SELECT created_at FROM device_jobs WHERE id=?", (job_id,)
                        ).fetchone()[0]
                        with db:
                            db.execute(
                                "UPDATE device_jobs SET status='waiting_mail',updated_at=? WHERE id=?",
                                (now(), job_id),
                            )
                    for _ in range(120 if job_id else 1):
                        result = collect_latest(db, reader, settings.secret("zip-password"), after)
                        if result["status"] != "waiting_mail":
                            status = (
                                "completed"
                                if result["status"] in {"accepted", "duplicate"}
                                else "needs_action"
                            )
                            with db:
                                event(db, "collection", json.dumps(result, ensure_ascii=False))
                                if job_id:
                                    db.execute(
                                        "UPDATE device_jobs SET status=?,updated_at=?,detail=? WHERE id=?",
                                        (status, now(), json.dumps(result, ensure_ascii=False), job_id),
                                    )
                            return
                        if job_id:
                            time.sleep(5)
                    if job_id:
                        with db:
                            db.execute(
                                "UPDATE device_jobs SET status='needs_action',updated_at=?,detail='메일 대기 시간이 끝났습니다. 내보내기를 반복하지 말고 수신함을 확인해 주세요.' WHERE id=?",
                                (now(), job_id),
                            )
                finally:
                    reader.close()
        except Exception as exc:  # noqa: BLE001 — redact provider errors at the background-task boundary.
            message = (
                str(exc)
                if isinstance(exc, ValueError)
                else "수집 과정에 오류가 발생했습니다. 연결 상태를 확인해 주세요."
            )
            with database() as db, db:
                event(db, "collection_error", message)
                if job_id:
                    db.execute(
                        "UPDATE device_jobs SET status='needs_action',updated_at=?,detail=? WHERE id=?",
                        (now(), message, job_id),
                    )
        finally:
            collection_lock.release()

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        response = templates.TemplateResponse(request=request, name="index.html", context={})
        response.set_cookie("aiagent-session", browser_token, httponly=True, samesite="strict")
        return response

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/summary")
    def summary(start: str | None = None, end: str | None = None):
        try:
            with database() as db:
                return summarize(db, start, end, include_details=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/api/transactions")
    def transactions(
        start: str | None = None,
        end: str | None = None,
        page: int = Query(1, ge=1, le=1_000_000),
        limit: int = Query(50, ge=1, le=100),
    ):
        try:
            bounds = date_bounds(start, end)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        with database() as db:
            db.execute("BEGIN")
            total = db.execute(
                "SELECT COUNT(*) FROM transactions WHERE transaction_date BETWEEN ? AND ?", bounds
            ).fetchone()[0]
            pages = max(1, (total + limit - 1) // limit)
            page = min(page, pages)
            items = db.execute(
                """SELECT transaction_date, transaction_time, transaction_type, category, subcategory,
                          description, amount, currency, payment_method, memo
                   FROM transactions WHERE transaction_date BETWEEN ? AND ?
                   ORDER BY transaction_date DESC, transaction_time DESC, import_id DESC, source_row DESC
                   LIMIT ? OFFSET ?""",
                (*bounds, limit, (page - 1) * limit),
            ).fetchall()
            return {"items": [dict(item) for item in items], "total": total, "page": page, "pages": pages}

    @app.get("/api/status")
    def status():
        with database() as db:
            return {
                "google_configured": bool(settings.google_token and settings.google_token.exists()),
                "password_configured": bool(settings.secret("zip-password")),
                "jobs": [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,created_at,updated_at,status,detail FROM device_jobs ORDER BY created_at DESC LIMIT 10"
                    )
                ],
                "events": [dict(r) for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 15")],
            }

    @app.post("/api/settings/password")
    async def password(request: Request):
        browser(request)
        body = await request.json()
        pin = body.get("password", "")
        if not isinstance(pin, str) or len(pin) != 4 or not pin.isascii() or not pin.isdigit():
            raise HTTPException(400, "내보내기 암호 4자리를 입력해 주세요.")
        settings.set_secret("zip-password", pin)
        return {"status": "configured"}

    @app.post("/api/collect")
    def collect_existing(request: Request, background: BackgroundTasks):
        browser(request)
        background.add_task(collect)
        return {"status": "collecting"}

    @app.post("/api/jobs")
    def request_export(request: Request):
        browser(request)
        with database() as db:
            return create_job(db)

    @app.post("/api/device/claim")
    async def device_claim(request: Request):
        worker(request)
        if not settings.secret("zip-password"):
            return JSONResponse({"status": "needs_password"}, status_code=409)
        body = await request.json()
        with database() as db:
            job = claim_job(db, body.get("worker", "mac"))
        return (
            {**job, "email": settings.account, "password": settings.secret("zip-password")}
            if job
            else {"status": "idle"}
        )

    @app.post("/api/device/finish")
    async def device_finish(request: Request, background: BackgroundTasks):
        worker(request)
        body = await request.json()
        try:
            with database() as db:
                ok = finish_job(db, body.get("id"), body.get("lease"), body.get("status"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if not ok:
            raise HTTPException(409, "처리 기한이 지난 작업이거나 이미 처리된 작업입니다.")
        if body["status"] == "submitted":
            background.add_task(collect, body["id"])
        return {"status": "recorded"}

    return app
