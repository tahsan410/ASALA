"""Error answers for the API. Visitors never see stack traces, SQL or connection details."""
import logging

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


def _safe_first_line(exc: BaseException) -> str:
    first = (str(exc).splitlines() or [""])[0]
    try:
        return redact(first)[:300]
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
            {"field": ".".join(str(p) for p in e.get("loc", ()) if p not in ("query", "path")), "message": e.get("msg", "Invalid value")}
            for e in exc.errors()
        ]
        # The rejected input is deliberately not echoed back.
        return JSONResponse(status_code=422, content={"detail": "Invalid request.", "errors": errors}, headers=NO_STORE)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):  # type: ignore[no-untyped-def]
        response = await http_exception_handler(request, exc)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ServiceUnavailable)
    async def unavailable(request: Request, exc: ServiceUnavailable) -> JSONResponse:
        logger.error("Service unavailable: %s", _safe_first_line(exc))
        return _unavailable()

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database error on %s: %s: %s", request.url.path, type(exc).__name__, _safe_first_line(exc))
        return _unavailable()

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unexpected error on %s: %s: %s", request.url.path, type(exc).__name__, _safe_first_line(exc))
        return JSONResponse(status_code=500, content={"detail": "Something went wrong."}, headers=NO_STORE)
