import argparse
import json
from datetime import date
from pathlib import Path

from .analysis import summarize
from .config import Settings
from .db import SCHEMA_VERSION, connect, initialize
from .importer import import_workbook


def main():
    parser = argparse.ArgumentParser(description="MyMoney 자금 분석 도구")
    parser.add_argument("--db", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    imp = commands.add_parser("import")
    imp.add_argument("file", type=Path)
    imp.add_argument("--exported-at")
    imp.add_argument("--start")
    imp.add_argument("--end")
    imp.add_argument("--accept-review", action="store_true")
    summary = commands.add_parser("summary")
    summary.add_argument("--start")
    summary.add_argument("--end")
    commands.add_parser("doctor")
    serve = commands.add_parser("serve")
    serve.add_argument("--demo", action="store_true", help="개인 데이터와 분리된 가상 DB로 실행")
    demo = commands.add_parser("demo-data", help="새 DB에 합성 가계부 생성 (기존 파일 덮어쓰기 불가)")
    demo.add_argument("--start", type=date.fromisoformat, default=date(2025, 12, 12))
    demo.add_argument("--end", type=date.fromisoformat, default=date(2026, 12, 11))
    demo.add_argument("--seed", type=int, default=1500)
    collect = commands.add_parser("collect")
    collect.add_argument("--after")
    commands.add_parser("request-export")
    commands.add_parser("jobs")
    device = commands.add_parser("device-doctor")
    device.add_argument("--config", type=Path)
    worker = commands.add_parser("device-worker")
    worker.add_argument("--config", required=True, type=Path)
    worker.add_argument("--token-file", required=True, type=Path)
    worker.add_argument("--server", default="http://127.0.0.1:18765")
    worker.add_argument("--once", action="store_true")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.db:
        settings.db_path = args.db
    try:
        if args.command == "demo-data":
            from .demo import DEMO_PATH, create_demo

            result = create_demo(args.db or DEMO_PATH, args.start, args.end, args.seed)
            print(json.dumps(result, ensure_ascii=False))
            return
        if args.command == "serve" and args.demo:
            from .demo import DEMO_PATH, demo_persona

            settings.db_path = args.db or DEMO_PATH
            if not demo_persona(settings.db_path):
                raise ValueError("가상 DB가 없습니다. 먼저 demo-data 명령으로 생성해 주세요.")
            settings.secret_dir = settings.db_path.parent / "demo-secrets"
            settings.google_token, settings.account = None, ""
        if args.command.startswith("device-"):
            from .device import device_doctor, run_worker

            result = (
                device_doctor(args.config)
                if args.command == "device-doctor"
                else run_worker(args.server, args.token_file, args.config, args.once)
            )
            print(json.dumps(result, ensure_ascii=False))
            return
        initialize(settings.db_path)
        db = connect(settings.db_path)
        if args.command == "init":
            result = {"status": "ready", "schema_version": SCHEMA_VERSION}
        elif args.command == "import":
            if bool(args.start) != bool(args.end):
                raise ValueError("시작일과 종료일을 함께 지정해 주세요.")
            result = import_workbook(
                db,
                args.file,
                args.exported_at,
                (args.start, args.end) if args.start else None,
                args.accept_review,
            )
        elif args.command == "summary":
            result = summarize(db, args.start, args.end)
        elif args.command == "doctor":
            result = {
                "database": str(settings.db_path.resolve()),
                "integrity": db.execute("PRAGMA integrity_check").fetchone()[0],
                "google_configured": bool(settings.google_token and settings.google_token.exists()),
                "zip_password_configured": bool(settings.secret("zip-password")),
            }
        elif args.command == "collect":
            from .mail import GmailReader, collect_latest

            if not settings.google_token or not settings.secret("zip-password"):
                raise ValueError("Gmail 연결과 ZIP 암호를 설정해 주세요.")
            reader = GmailReader(settings.google_token, settings.account)
            try:
                result = collect_latest(db, reader, settings.secret("zip-password"), args.after)
            finally:
                reader.close()
        elif args.command == "request-export":
            from .jobs import create_job

            result = create_job(db)
        elif args.command == "jobs":
            result = [
                dict(r)
                for r in db.execute(
                    "SELECT id,created_at,updated_at,status,detail FROM device_jobs ORDER BY created_at DESC LIMIT 10"
                )
            ]
        else:
            db.close()
            import uvicorn

            from .web import create_app

            uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, access_log=False)
            return
        db.close()
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "파일 또는 실행 환경을 확인해 주세요."
        print(json.dumps({"status": "error", "message": message}, ensure_ascii=False))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
