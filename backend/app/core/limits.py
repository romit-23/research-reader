"""Limits on login attempts and request size."""
import threading
import time

from fastapi import HTTPException
from starlette.responses import JSONResponse

from app.core.config import LOGIN_MAX_FAILURES, LOGIN_WINDOW_SECONDS, MAX_UPLOAD_MB

MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
# A file upload carries a little extra data around the file itself
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
TOO_LARGE = f"File is too large. The limit is {MAX_UPLOAD_MB} MB."


class LoginLimiter:
    """Pause logins for an account after too many wrong passwords.

    Counts are kept in memory: they reset on restart and are not shared between processes.
    """

    def __init__(self, max_failures: int, window_seconds: int, max_accounts: int = 10_000):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.max_accounts = max_accounts
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def start_attempt(self, account: str) -> None:
        """Count the attempt before checking the password, so parallel guesses cannot slip past."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            recent = [t for t in self._attempts.pop(account, []) if t > cutoff]
            if len(recent) >= self.max_failures:
                self._attempts[account] = recent
                wait = int(recent[0] + self.window_seconds - now) + 1
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed logins. Please try again later.",
                    headers={"Retry-After": str(wait)},
                )
            if len(self._attempts) >= self.max_accounts:
                del self._attempts[next(iter(self._attempts))]  # the least recently used
            self._attempts[account] = [*recent, now]

    def succeeded(self, account: str) -> None:
        with self._lock:
            self._attempts.pop(account, None)


login_limiter = LoginLimiter(LOGIN_MAX_FAILURES, LOGIN_WINDOW_SECONDS)


class BodySizeLimitMiddleware:
    """Refuse oversized requests while they arrive, before they fill the disk or memory."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > self.max_bytes:
            return await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, limited_receive, send)


def check_pdf(data: bytes) -> None:
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=TOO_LARGE)
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(status_code=400, detail="This file is not a PDF.")
