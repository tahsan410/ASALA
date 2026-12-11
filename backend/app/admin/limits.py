"""A body size limit for the admin uploads.

The checkout middleware (`app.checkout.limits`) is left exactly as it was: this
is a separate instance for the `/api/admin` prefix only, so the M4 checkout
behaviour is untouched.
"""
import json
from typing import Any

from fastapi import HTTPException

MAX_ADMIN_BODY_BYTES = 10 * 1024 * 1024  # 10 MiB


class _BodyTooLarge(HTTPException):
    """A FastAPI HTTPException on purpose: any other error while reading the body becomes a 400."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="Request body too large.")


class AdminBodySizeLimitMiddleware:
    """Pure ASGI middleware: bodies under `path_prefix` may not exceed `max_bytes`."""

    def __init__(self, app: Any, max_bytes: int = MAX_ADMIN_BODY_BYTES, path_prefix: str = "/api/admin") -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.path_prefix = path_prefix

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH") or not scope["path"].startswith(self.path_prefix):
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers", [])).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await self._too_large(send)
            return

        received = 0
        started = False

        async def counting_receive() -> Any:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Any) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await self._too_large(send)

    async def _too_large(self, send: Any) -> None:
        body = json.dumps({"detail": "Request body too large."}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")],
            }
        )
        await send({"type": "http.response.body", "body": body})
