"""Public deployment entry point: fresh synthetic seed, isolated visitors, no personal integrations."""

from pathlib import Path

from .config import Settings
from .demo import create_demo, demo_persona
from .web import create_app


def main():
    settings = Settings.from_env()
    if not settings.public_demo:
        raise ValueError("공개 데모 설정이 필요합니다.")
    if settings.google_token or settings.account:
        raise ValueError("공개 서버에는 개인 메일 설정을 연결할 수 없습니다.")
    if settings.db_path.resolve() != Path("/appdata/seed.sqlite3"):
        raise ValueError("공개 서버는 전용 가상 데이터 경로만 사용할 수 있습니다.")
    if not settings.db_path.exists():
        create_demo(settings.db_path)
    if not demo_persona(settings.db_path):
        raise ValueError("공개 서버에는 가상 데이터만 사용할 수 있습니다.")
    import uvicorn

    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=settings.port,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1,172.30.231.1,172.30.231.3",
        access_log=False,
    )


if __name__ == "__main__":
    main()
