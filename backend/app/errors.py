"""Error answers for the API. Visitors never see stack traces, SQL or connection details."""
import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.db import redact

logger = logging.getLogger("asala.api")
NO_STORE = {"Cache-Control": "no-store"}


class ServiceUnavailable(Exception):
    """The database is not configured or cannot be reached."""


class TrackingUnavailable(Exception):
    """The public tracking cannot serve right now.

    Raised when the tracking secret configuration is missing or the rotation
    is unsafe. The endpoint **fails closed** in that case: it refuses to
    answer rather than falling back to an unkeyed hash.

    The message names the configuration problem and never a secret value.
    """


class CheckoutError(Exception):
    """A checkout request that cannot be accepted. `code` is stable (the website maps it to a Bangla message);
    `message` is a short English text without personal data. `extra` is added to the JSON answer."""

    def __init__(self, code: str, message: str, status_code: int = 422, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra


class AdminError(Exception):
    """An admin request that cannot be accepted. `code` is stable; `message` is short English text
    without personal data, secrets or internal detail."""

    def __init__(self, code: str, message: str, status_code: int = 400, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra


# Long digit runs (phone numbers), TrxID-like tokens and e-mail addresses must never reach a log line.
_SENSITIVE = re.compile(r"\+?\d[\d\s-]{5,}\d|[\w.+-]+@[\w-]+\.[\w.]+|\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,20}\b")


def _safe_first_line(exc: BaseException) -> str:
    first = (str(exc).splitlines() or [""])[0]
    try:
        return _SENSITIVE.sub("***", redact(first))[:300]
    except Exception:  # noqa: BLE001 - logging must never fail the request
        return "(message hidden)"


def _unavailable() -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "The service is temporarily unavailable. Please try again in a moment."},
        headers={**NO_STORE, "Retry-After": "5"},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(p) for p in e.get("loc", ()) if p not in ("query", "path", "body")), "message": e.get("msg", "Invalid value")}
            for e in exc.errors()
        ]
        # The rejected input is deliberately not echoed back.
        return JSONResponse(status_code=422, content={"detail": "Invalid request.", "errors": errors}, headers=NO_STORE)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):  # type: ignore[no-untyped-def]
        response = await http_exception_handler(request, exc)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(CheckoutError)
    async def checkout_error(request: Request, exc: CheckoutError) -> JSONResponse:
        # Expected business answers (stock, prices, payment rules). Nothing personal is logged.
        logger.info("Checkout refused: %s", exc.code)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code, **exc.extra}, headers=NO_STORE)

    @app.exception_handler(ServiceUnavailable)
    async def unavailable(request: Request, exc: ServiceUnavailable) -> JSONResponse:
        logger.error("Service unavailable: %s", _safe_first_line(exc))
        return _unavailable()

    @app.exception_handler(TrackingUnavailable)
    async def tracking_unavailable(request: Request, exc: TrackingUnavailable) -> JSONResponse:
        # The tracking fails closed. The reason names the configuration
        # problem and never a secret value; it is logged, not returned.
        logger.error("Public tracking unavailable: %s", _safe_first_line(exc))
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Order tracking is temporarily unavailable. Please try again in a moment.",
                "code": "tracking_unavailable",
            },
            headers={**NO_STORE, "Retry-After": "30"},
        )

    @app.exception_handler(AdminError)
    async def admin_error(request: Request, exc: AdminError) -> JSONResponse:
        # Expected business answers (not signed in, not allowed, bad image). Nothing secret is logged.
        logger.info("Admin request refused: %s", exc.code)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code, **exc.extra}, headers=NO_STORE)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database error on %s: %s: %s", request.url.path, type(exc).__name__, _safe_first_line(exc))
        return _unavailable()

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unexpected error on %s: %s: %s", request.url.path, type(exc).__name__, _safe_first_line(exc))
        return JSONResponse(status_code=500, content={"detail": "Something went wrong."}, headers=NO_STORE)
