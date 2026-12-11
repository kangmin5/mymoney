import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    db_path: Path
    secret_dir: Path
    google_token: Path | None = None
    account: str = ""
    port: int = 8765
    public_demo: bool = False
    public_host: str = "www.utosoftware.com"
    session_dir: Path | None = None
    session_ttl: int = 7200
    session_capacity: int = 50

    @classmethod
    def from_env(cls):
        return cls(
            Path(os.environ.get("AIAGENT_DB", "data/banksalad.sqlite3")),
            Path(os.environ.get("AIAGENT_SECRETS", str(Path.home() / ".config/mymoney"))),
            Path(os.environ["AIAGENT_GOOGLE_TOKEN"]) if os.environ.get("AIAGENT_GOOGLE_TOKEN") else None,
            os.environ.get("AIAGENT_ACCOUNT", ""),
            int(os.environ.get("AIAGENT_PORT", "8765")),
            public_demo=os.environ.get("AIAGENT_PUBLIC_DEMO") == "1",
            public_host=os.environ.get("AIAGENT_PUBLIC_HOST", "www.utosoftware.com"),
            session_dir=Path(os.environ["AIAGENT_SESSION_DIR"])
            if os.environ.get("AIAGENT_SESSION_DIR")
            else None,
        )

    def secret(self, name):
        if name not in {"worker-token", "zip-password"}:
            raise ValueError("허용되지 않은 설정입니다.")
        p = self.secret_dir / name
        return p.read_text().strip() if p.exists() else None

    def set_secret(self, name, value):
        if name not in {"worker-token", "zip-password"}:
            raise ValueError("허용되지 않은 설정입니다.")
        self.secret_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        p = self.secret_dir / name
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value)
        os.chmod(p, 0o600)

    def worker_token(self):
        token = self.secret("worker-token")
        if not token:
            token = secrets.token_urlsafe(32)
            self.set_secret("worker-token", token)
        return token
