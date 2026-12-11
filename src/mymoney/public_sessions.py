"""Bounded, temporary demo databases; each browser edits its own copy."""

import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


class SessionCapacityError(Exception):
    pass


@dataclass
class VisitorSession:
    token: str
    path: Path
    expires: float
    active: int = 0


class VisitorSessions:
    def __init__(self, seed, directory, ttl=7200, capacity=50, clock=time.monotonic):
        if ttl <= 0 or capacity <= 0:
            raise ValueError("세션 제한은 양수여야 합니다.")
        self.seed = Path(seed).resolve()
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.ttl, self.capacity, self.clock = ttl, capacity, clock
        self.sessions = {}
        self.lock = threading.Lock()

    def acquire(self, token, create=False):
        with self.lock:
            now = self.clock()
            for key, session in list(self.sessions.items()):
                if session.expires <= now and session.active == 0:
                    session.path.unlink(missing_ok=True)
                    del self.sessions[key]
            session = (
                self.sessions.get(token) if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else None
            )
            if session and session.expires <= now:
                session = None
            if session is None and create:
                if len(self.sessions) >= self.capacity:
                    raise SessionCapacityError
                token = secrets.token_urlsafe(32)
                path = self.directory / f"visitor-{token}.sqlite3"
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                try:
                    with (
                        closing(sqlite3.connect(self.seed.as_uri() + "?mode=ro", uri=True)) as source,
                        closing(sqlite3.connect(path)) as destination,
                    ):
                        source.backup(destination)
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
                session = VisitorSession(token, path, now + self.ttl)
                self.sessions[token] = session
            if session:
                session.active += 1
            return session

    def release(self, session):
        with self.lock:
            session.active -= 1
