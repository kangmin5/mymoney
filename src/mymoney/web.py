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
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .analysis import dashboard_summary, date_bounds, summarize
from .classification import Override, Rule, TransactionNote, classified_transactions, list_rules, save_rule
from .db import connect, event, initialize, now
from .demo import demo_persona
from .jobs import claim_job, create_job, finish_job
from .mail import GmailReader, collect_latest
from .public_sessions import SessionCapacityError, VisitorSessions


def create_app(settings):
    if settings.public_demo:
        if not demo_persona(settings.db_path):
            raise ValueError("공개 모드는 가상 데이터 DB만 사용할 수 있습니다.")
        if settings.google_token or settings.account:
            raise ValueError("공개 모드에는 개인 메일 설정을 연결할 수 없습니다.")
        if not settings.session_dir or settings.public_host != "www.utosoftware.com":
            raise ValueError("공개 도메인과 데모 세션 경로를 확인해 주세요.")
    initialize(settings.db_path)
    persona = demo_persona(settings.db_path)
    worker_token = "" if settings.public_demo else settings.worker_token()
    browser_token = secrets.token_urlsafe(32)
    visitors = (
        VisitorSessions(
            settings.db_path, settings.session_dir, settings.session_ttl, settings.session_capacity
        )
        if settings.public_demo
        else None
    )
    app = FastAPI(title="MyMoney", docs_url=None, redoc_url=None)
    allowed_hosts = ["127.0.0.1", "localhost", "[::1]"]
    if settings.public_demo:
        allowed_hosts.append(settings.public_host)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    base = Path(__file__).parent
    app.mount("/static", StaticFiles(directory=base / "static"), name="static")
    templates = Jinja2Templates(directory=base / "templates")
    collection_lock = threading.Lock()

    @contextmanager
    def database(request=None):
        if settings.public_demo:
            if request is None or not hasattr(request.state, "visitor"):
                raise RuntimeError("공개 요청에는 방문자 DB가 필요합니다.")
            path = request.state.visitor.path
        else:
            path = settings.db_path
        db = connect(path)
        try:
            yield db
        finally:
            db.close()

    @app.middleware("http")
    async def visitor_database(request, call_next):
        if visitors is None or request.url.path.startswith("/static/") or request.url.path == "/api/health":
            return await call_next(request)
        if request.url.hostname not in allowed_hosts:
            return JSONResponse({"detail": "허용되지 않은 도메인입니다."}, status_code=400)
        if request.url.hostname == settings.public_host and request.url.scheme != "https":
            return RedirectResponse(str(request.url.replace(scheme="https")), status_code=308)
        pages = {"/", "/dashboard", "/analysis", "/ledger", "/classifications", "/assets", "/automation"}
        create = request.method == "GET" and request.url.path in pages
        try:
            session = visitors.acquire(request.cookies.get("aiagent-session"), create=create)
        except SessionCapacityError:
            return JSONResponse(
                {"detail": "데모 방문자가 많습니다. 잠시 후 다시 접속해 주세요."},
                status_code=503,
                headers={"Retry-After": "60"},
            )
        if session is None:
            return JSONResponse(
                {"detail": "데모 세션이 만료되었습니다. 페이지를 새로고침해 주세요."}, status_code=403
            )
        request.state.visitor = session
        try:
            response = await call_next(request)
        finally:
            visitors.release(session)
        if create:
            remaining = max(1, int(session.expires - visitors.clock()))
            response.set_cookie(
                "aiagent-session",
                session.token,
                httponly=True,
                secure=True,
                samesite="strict",
                max_age=remaining,
            )
        return response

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
            request.cookies.get("aiagent-session", ""),
            request.state.visitor.token if settings.public_demo else browser_token,
        ):
            raise HTTPException(403, "대시보드에서 실행해 주세요.")

    def real_data_only():
        if persona:
            raise HTTPException(409, "가상 데이터에서는 실제 메일 수집·기기 갱신을 사용할 수 없습니다.")

    def worker(request):
        if settings.public_demo:
            real_data_only()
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

    @app.get("/dashboard", response_class=HTMLResponse)
    @app.get("/analysis", response_class=HTMLResponse)
    @app.get("/ledger", response_class=HTMLResponse)
    @app.get("/classifications", response_class=HTMLResponse)
    @app.get("/assets", response_class=HTMLResponse)
    @app.get("/automation", response_class=HTMLResponse)
    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        page = request.url.path.strip("/") or "dashboard"
        titles = {
            "dashboard": "Dashboard",
            "analysis": "월별·기간별 분석",
            "ledger": "가계부 내역",
            "classifications": "분류 설정",
            "assets": "자산과 부채",
            "automation": "에이전트 실행",
        }
        response = templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "page": page,
                "page_title": titles[page],
                "demo_persona": persona,
                "public_demo": settings.public_demo,
            },
        )
        if not settings.public_demo:
            response.set_cookie("aiagent-session", browser_token, httponly=True, samesite="strict")
        return response

    @app.get("/api/dashboard")
    def dashboard_data(request: Request):
        with database(request) as db:
            db.execute("BEGIN")
            return dashboard_summary(db)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/summary")
    def summary(request: Request, start: str | None = None, end: str | None = None):
        try:
            with database(request) as db:
                return summarize(db, start, end, include_details=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/api/transactions")
    def transactions(
        request: Request,
        start: str | None = None,
        end: str | None = None,
        page: int = Query(1, ge=1, le=1_000_000),
        limit: int = Query(50, ge=1, le=100),
    ):
        try:
            bounds = date_bounds(start, end)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        with database(request) as db:
            db.execute("BEGIN")
            items = sorted(
                classified_transactions(db, *bounds),
                key=lambda row: (row["transaction_date"], row["transaction_time"] or "", row["source_row"]),
                reverse=True,
            )
            total = len(items)
            pages = max(1, (total + limit - 1) // limit)
            page = min(page, pages)
            return {
                "items": items[(page - 1) * limit : page * limit],
                "total": total,
                "page": page,
                "pages": pages,
            }

    @app.get("/api/classification/rules")
    def classification_rules(request: Request):
        with database(request) as db:
            return list_rules(db)

    @app.post("/api/classification/rules")
    def update_classification_rule(request: Request, rule: Rule):
        browser(request)
        with database(request) as db:
            rule_id = save_rule(db, rule)
        if rule_id is None:
            raise HTTPException(404, "분류 규칙을 찾을 수 없습니다.")
        return {"id": rule_id}

    @app.post("/api/classification/rules/{rule_id}/remove")
    def remove_classification_rule(request: Request, rule_id: int):
        browser(request)
        if not 1 <= rule_id < 2**63:
            raise HTTPException(404, "분류 규칙을 찾을 수 없습니다.")
        with database(request) as db, db:
            db.execute("DELETE FROM classification_rules WHERE id=?", (rule_id,))
        return {"status": "removed"}

    @app.post("/api/classification/override")
    def update_classification_override(request: Request, override: Override):
        browser(request)
        with database(request) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if override.category is None:
                db.execute("DELETE FROM classification_overrides WHERE transaction_key=?", (override.key,))
            else:
                if not any(
                    item["key"] == override.key
                    for item in classified_transactions(db, *date_bounds(None, None))
                ):
                    raise HTTPException(404, "거래를 찾을 수 없습니다. 목록을 새로고침해 주세요.")
                db.execute(
                    """INSERT INTO classification_overrides
                       (transaction_key,category,subcategory,transaction_type,additional_description) VALUES (?,?,?,?,?)
                       ON CONFLICT(transaction_key) DO UPDATE SET category=excluded.category,
                       subcategory=excluded.subcategory,transaction_type=excluded.transaction_type,
                       additional_description=excluded.additional_description""",
                    (
                        override.key,
                        override.category,
                        override.subcategory,
                        override.transaction_type,
                        override.additional_description,
                    ),
                )
        return {"status": "saved"}

    @app.post("/api/transactions/note")
    def update_transaction_note(request: Request, note: TransactionNote):
        browser(request)
        with database(request) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not any(
                item["key"] == note.key for item in classified_transactions(db, *date_bounds(None, None))
            ):
                raise HTTPException(404, "거래를 찾을 수 없습니다. 목록을 새로고침해 주세요.")
            if note.note:
                db.execute(
                    """INSERT INTO transaction_notes(transaction_key,note) VALUES (?,?)
                       ON CONFLICT(transaction_key) DO UPDATE SET note=excluded.note""",
                    (note.key, note.note),
                )
            else:
                db.execute("DELETE FROM transaction_notes WHERE transaction_key=?", (note.key,))
        return {"status": "saved"}

    @app.get("/api/status")
    def status(request: Request):
        with database(request) as db:
            return {
                "demo": bool(persona),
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
        real_data_only()
        body = await request.json()
        pin = body.get("password", "")
        if not isinstance(pin, str) or len(pin) != 4 or not pin.isascii() or not pin.isdigit():
            raise HTTPException(400, "내보내기 암호 4자리를 입력해 주세요.")
        settings.set_secret("zip-password", pin)
        return {"status": "configured"}

    @app.post("/api/collect")
    def collect_existing(request: Request, background: BackgroundTasks):
        browser(request)
        real_data_only()
        background.add_task(collect)
        return {"status": "collecting"}

    @app.post("/api/jobs")
    def request_export(request: Request):
        browser(request)
        real_data_only()
        with database(request) as db:
            return create_job(db)

    @app.post("/api/device/claim")
    async def device_claim(request: Request):
        worker(request)
        real_data_only()
        if not settings.secret("zip-password"):
            return JSONResponse({"status": "needs_password"}, status_code=409)
        body = await request.json()
        with database(request) as db:
            job = claim_job(db, body.get("worker", "mac"))
        return (
            {**job, "email": settings.account, "password": settings.secret("zip-password")}
            if job
            else {"status": "idle"}
        )

    @app.post("/api/device/finish")
    async def device_finish(request: Request, background: BackgroundTasks):
        worker(request)
        real_data_only()
        body = await request.json()
        try:
            with database(request) as db:
                ok = finish_job(db, body.get("id"), body.get("lease"), body.get("status"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if not ok:
            raise HTTPException(409, "처리 기한이 지난 작업이거나 이미 처리된 작업입니다.")
        if body["status"] == "submitted":
            background.add_task(collect, body["id"])
        return {"status": "recorded"}

    return app
