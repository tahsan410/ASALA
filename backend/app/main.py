from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.catalog.router import router as catalog_router
from app.checkout.limits import BodySizeLimitMiddleware
from app.checkout.router import router as checkout_router
from app.config import get_settings
from app.errors import register_error_handlers

settings = get_settings()
is_production = settings.app_env == "production"

app = FastAPI(
    title="ASALA API",
    docs_url=None if is_production else "/docs",
    redoc_url=None,
    openapi_url=None if is_production else "/openapi.json",
)

# Added first = inner. The CORS middleware is added last so it is outermost and also decorates error answers.
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # POST + Content-Type: the checkout sends JSON, so browsers on another address (Cloudflare Pages -> Render)
    # first ask permission with an OPTIONS request. Nothing else is allowed.
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

app.include_router(catalog_router)
app.include_router(checkout_router)
register_error_handlers(app)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    """Liveness check. Deliberately never touches the database."""
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}
