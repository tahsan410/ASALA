"""Public, read-only catalogue endpoints."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from sqlalchemy.orm import Session

from app.catalog import service
from app.catalog.schemas import CategoryList, ProductDetail, ProductPage
from app.catalog.util import SLUG_PATTERN, clean_search_text
from app.config import get_settings
from app.deps import get_session

router = APIRouter(prefix="/api", tags=["catalogue"])

# Public catalogue data may be cached briefly by the browser and by Cloudflare.
CACHE_PUBLIC = "public, max-age=30, stale-while-revalidate=120"

SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/categories", response_model=CategoryList)
def get_categories(response: Response, session: SessionDep) -> CategoryList:
    """Active categories that have at least one product on sale."""
    result = service.list_categories(session, cloud_name=get_settings().cloudinary_cloud_name)
    response.headers["Cache-Control"] = CACHE_PUBLIC
    return result


@router.get("/products", response_model=ProductPage)
def get_products(
    response: Response,
    session: SessionDep,
    category: Annotated[str | None, Query(max_length=100, pattern=SLUG_PATTERN, description="Category slug")] = None,
    q: Annotated[str | None, Query(max_length=200, description="Search words")] = None,
    sort: Annotated[Literal["featured", "price_asc", "price_desc", "newest"], Query()] = "featured",
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> ProductPage:
    """Products on sale, optionally filtered by category and search words."""
    result = service.list_products(
        session,
        category_slug=category,
        search=clean_search_text(q),
        sort=sort,
        limit=limit,
        offset=offset,
        cloud_name=get_settings().cloudinary_cloud_name,
    )
    response.headers["Cache-Control"] = CACHE_PUBLIC
    return result


@router.get("/products/{slug}", response_model=ProductDetail)
def get_product(
    slug: Annotated[str, Path(max_length=100, pattern=SLUG_PATTERN)],
    response: Response,
    session: SessionDep,
) -> ProductDetail:
    """One product on sale, with all its variants and images."""
    result = service.get_product(session, slug, cloud_name=get_settings().cloudinary_cloud_name)
    if result is None:
        raise HTTPException(status_code=404, detail="Product not found")
    response.headers["Cache-Control"] = CACHE_PUBLIC
    return result
