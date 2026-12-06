"""Guest checkout endpoints. Public: no login. Nothing here is ever cached."""
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.checkout import service
from app.checkout.schemas import CheckoutOptions, CheckoutRequest, OrderConfirmation
from app.config import get_settings
from app.deps import get_session, get_write_session

router = APIRouter(prefix="/api/checkout", tags=["checkout"])

NO_STORE = "no-store"

ReadSession = Annotated[Session, Depends(get_session)]
WriteSession = Annotated[Session, Depends(get_write_session)]


@router.get("/options", response_model=CheckoutOptions)
def get_checkout_options(response: Response, session: ReadSession) -> CheckoutOptions:
    """Delivery zones with their charges, and where to send the advance payment."""
    settings = get_settings()
    result = service.get_options(session, settings.bkash_number, settings.nagad_number)
    response.headers["Cache-Control"] = NO_STORE
    return result


@router.post("/orders", response_model=OrderConfirmation, status_code=201)
def place_order(payload: CheckoutRequest, response: Response, session: WriteSession) -> OrderConfirmation:
    """Place a guest order. 201 for a new order, 200 when the same checkout attempt is sent again."""
    confirmation, created = service.place_order(session, payload)
    response.status_code = 201 if created else 200
    response.headers["Cache-Control"] = NO_STORE
    return confirmation
