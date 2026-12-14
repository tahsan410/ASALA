"""The public order-tracking endpoint. Public: no login. Nothing here is ever cached.

The endpoint answers three things, and nothing else:

* the order, when the order number and the phone match;
* the one generic "not found" answer, when they do not;
* the rate-limit answer, when the identifier has made too many failed
  attempts.

**It fails closed.** Before anything else, the secret configuration is
checked. A server that is misconfigured answers with a 503 and a message
that says the tracking is unavailable - never a lookup, never a hash written
without a key.

**It is disabled until the owner turns it on.** `ASALA_TRACKING_ENABLED`
must be true. The tracking stays off while the retention cleanup is not yet
running in production, because an endpoint that counts failures and never
cleans them up would grow the table without bound.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.deps import get_write_session
from app.errors import TrackingUnavailable
from app.tracking import service
from app.tracking.schemas import TrackingOrderOut, TrackingRequest

router = APIRouter(prefix="/api/tracking", tags=["tracking"])

NO_STORE = "no-store"

WriteSession = Annotated[Session, Depends(get_write_session)]


@router.post("/lookup", response_model=TrackingOrderOut)
def look_up_order(
    payload: TrackingRequest,
    request: Request,
    response: Response,
    session: WriteSession,
) -> TrackingOrderOut:
    """Look up one order with the order number and the phone number."""
    settings = service.get_settings()
    if not settings.tracking_enabled:
        response.headers["Cache-Control"] = NO_STORE
        raise TrackingUnavailable("the public tracking is not enabled")

    client_host = request.client.host if request.client else None
    client_address = service.client_address_from_request(
        socket_host=client_host,
        forwarded_header=request.headers.get("x-forwarded-for"),
    )

    try:
        result = service.track_order(
            session,
            order_number=payload.order_number,
            phone=payload.phone,
            client_address=client_address,
        )
    except service.TrackingRateLimited as limited:
        response.headers["Cache-Control"] = NO_STORE
        response.headers["Retry-After"] = str(limited.decision.retry_after_seconds)
        raise _rate_limited(limited) from None
    except service.TrackingNotFound:
        response.headers["Cache-Control"] = NO_STORE
        raise _not_found() from None

    response.headers["Cache-Control"] = NO_STORE
    return TrackingOrderOut.model_validate(result)


def _not_found() -> Exception:
    """The one generic answer. Nothing says which part was wrong."""
    from fastapi import HTTPException

    return HTTPException(
        status_code=404,
        detail={
            "code": "order_not_found",
            "message": "We could not find an order with these details.",
        },
    )


def _rate_limited(limited: service.TrackingRateLimited) -> Exception:
    """The answer when the per-identifier limit has been reached."""
    from fastapi import HTTPException

    return HTTPException(
        status_code=429,
        detail={
            "code": "rate_limited",
            "message": "Too many attempts. Please try again in a few minutes.",
            "retry_after_seconds": limited.decision.retry_after_seconds,
        },
    )


__all__ = ["router"]
