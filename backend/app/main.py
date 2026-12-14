from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.admin.images_router import router as admin_images_router
from app.admin.limits import AdminBodySizeLimitMiddleware
from app.admin.orders_router import router as admin_orders_router
from app.admin.products_router import router as admin_products_router
from app.admin.router import router as admin_auth_router
from app.admin.staff_router import router as admin_staff_router
from app.catalog.router import router as catalog_router
from app.checkout.limits import BodySizeLimitMiddleware
from app.checkout.router import router as checkout_router
from app.config import get_settings
from app.errors import register_error_handlers
from app.tracking.router import router as tracking_router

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
app.add_middleware(AdminBodySizeLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # POST + Content-Type: the checkout sends JSON, so browsers on another address (Cloudflare Pages -> Render)
    # first ask permission with an OPTIONS request. The admin sends a bearer token and, for an upload,
    # a multipart body, so Authorization is allowed too.
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)

app.include_router(catalog_router)
app.include_router(checkout_router)
app.include_router(tracking_router)
app.include_router(admin_auth_router)
# The picture routes are registered first: they answer
# `/api/admin/products/{product_id}/images`, and the product router owns the
# `/api/admin/products/{product_id}` shape. Registering the pictures first
# keeps the two from competing for the same path.
app.include_router(admin_images_router)
app.include_router(admin_products_router)
app.include_router(admin_staff_router)
app.include_router(admin_orders_router)
register_error_handlers(app)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    """Liveness check. Deliberately never touches the database."""
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}
