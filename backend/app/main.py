from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings

settings = get_settings()
is_production = settings.app_env == "production"

app = FastAPI(
    title="ASALA API",
    docs_url=None if is_production else "/docs",
    redoc_url=None,
    openapi_url=None if is_production else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET"],
    allow_headers=[],
)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    """Liveness check. Deliberately never touches the database."""
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}
