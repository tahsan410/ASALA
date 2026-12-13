"""The product rules that need no database.

These are the decisions that are easy to get wrong and expensive to get
wrong: the slug, the money, the price rules and the shape of the audit
payload.
"""
import uuid
from decimal import Decimal

import pytest

from app.admin import products_service
from app.admin.product_schemas import (
    ProductCreateRequest,
    ProductUpdateRequest,
    StockAdjustmentRequest,
    VariantCreateRequest,
    VariantUpdateRequest,
)
from app.errors import AdminError


# ---- the slug -------------------------------------------------------------------------------


def test_the_slug_comes_from_the_name():
    assert products_service.slugify("ASALA Sylheti Premium Tea") == "asala-sylheti-premium-tea"


def test_the_slug_drops_the_punctuation_and_the_extra_spaces():
    assert products_service.slugify("  Honey & Nuts!!  Mix  ") == "honey-nuts-mix"


def test_the_slug_never_starts_or_ends_with_a_dash():
    assert products_service.slugify("---Tea---") == "tea"


def test_a_name_without_latin_letters_leaves_an_empty_slug():
    """A Bangla name has no letters that can go into a web address."""
    assert products_service.slugify("সিলেটি চা") == ""


def test_the_slug_keeps_the_digits():
    assert products_service.slugify("ASALA 250g Tea") == "asala-250g-tea"


def test_a_long_name_does_not_make_an_endless_slug():
    assert len(products_service.slugify("a" * 500)) <= 255


# ---- the money -----------------------------------------------------------------------------


def test_a_price_becomes_two_decimals():
    assert products_service._decimal("12.5", "price") == Decimal("12.50")


def test_a_price_may_be_given_as_a_number():
    assert products_service._decimal(12.5, "price") == Decimal("12.50")


def test_a_negative_price_is_refused():
    with pytest.raises(AdminError) as info:
        products_service._decimal("-1", "price")
    assert info.value.code == "invalid_price"


def test_a_price_that_is_not_a_number_is_refused():
    with pytest.raises(AdminError) as info:
        products_service._decimal("free", "price")
    assert info.value.code == "invalid_price"


def test_a_price_that_is_not_finite_is_refused():
    with pytest.raises(AdminError) as info:
        products_service._decimal("NaN", "price")
    assert info.value.code == "invalid_price"


def test_a_price_of_zero_is_allowed():
    """A free sample is legitimate; the database only refuses a negative one."""
    assert products_service._decimal("0", "price") == Decimal("0.00")


def test_a_price_that_is_absurdly_large_is_refused():
    with pytest.raises(AdminError) as info:
        products_service._decimal("99999999999", "price")
    assert info.value.code == "invalid_price"


# ---- the request shapes --------------------------------------------------------------------


def test_a_price_arrives_as_a_string_even_when_a_number_is_sent():
    request = VariantCreateRequest(sku="A-1", label="250 g", net_weight_g=250, price=350)
    assert request.price == "350.00"


def test_the_previous_price_may_be_left_out():
    request = VariantCreateRequest(sku="A-1", label="250 g", net_weight_g=250, price="350")
    assert request.compare_at_price is None


def test_specifications_must_be_an_object():
    with pytest.raises(ValueError):
        ProductCreateRequest(
            name_bn="চা",
            category_id=uuid.uuid4(),
            specifications=["not", "an", "object"],  # type: ignore[arg-type]
        )


def test_specifications_that_are_left_out_become_an_empty_object():
    request = ProductCreateRequest(name_bn="চা", category_id=uuid.uuid4())
    assert request.specifications == {}


def test_the_api_offers_no_attributes_field():
    """There is no `attributes` column, so the API does not pretend to have one.

    Accepting a field that is silently thrown away would tell the admin that
    something was saved when nothing was.
    """
    request = ProductCreateRequest(name_bn="চা", category_id=uuid.uuid4())
    assert not hasattr(request, "attributes")
    update = ProductUpdateRequest(name_bn="চা")
    assert not hasattr(update, "attributes")


def test_an_ordinary_edit_carries_no_lifecycle_field():
    """The lifecycle has its own endpoints, so an edit can never undo it."""
    request = ProductUpdateRequest(name_bn="নতুন নাম")
    assert not hasattr(request, "is_active")
    assert not hasattr(request, "archived")
    assert not hasattr(request, "deleted_at")


def test_a_stock_adjustment_must_name_a_direction():
    with pytest.raises(ValueError):
        StockAdjustmentRequest(quantity_delta=5, direction="sideways", reason="because")


def test_a_stock_adjustment_needs_a_reason():
    with pytest.raises(ValueError):
        StockAdjustmentRequest(quantity_delta=5, direction="in", reason="")


def test_a_stock_adjustment_quantity_must_be_positive():
    with pytest.raises(ValueError):
        StockAdjustmentRequest(quantity_delta=0, direction="in", reason="because")


def test_a_variant_weight_must_be_positive():
    with pytest.raises(ValueError):
        VariantCreateRequest(sku="A-1", label="x", net_weight_g=0, price="1")


def test_the_public_state_of_a_product_needs_an_active_variant():
    """A product with no sellable variant is never public."""
    view = products_service.ProductView(
        id=uuid.uuid4(),
        slug="tea",
        name_bn="চা",
        name_en=None,
        category_id=uuid.uuid4(),
        category_name="চা",
        short_description=None,
        description=None,
        ingredients=None,
        usage_instructions=None,
        specifications={},
        is_active=True,
        is_archived=False,
        is_featured=False,
        seo_title=None,
        seo_description=None,
        created_at=None,  # type: ignore[arg-type]
        updated_at=None,  # type: ignore[arg-type]
    )
    assert view.is_public is False

    view.variants.append(
        products_service.VariantView(
            id=uuid.uuid4(),
            product_id=view.id,
            sku="A-1",
            label="250 g",
            net_weight_g=250,
            price=Decimal("350"),
            compare_at_price=None,
            is_active=True,
            sort_order=0,
            is_archived=False,
            on_hand_qty=0,
            available_qty=0,
            low_stock_threshold=None,
        )
    )
    assert view.is_public is True


def test_an_archived_product_is_never_public():
    view = products_service.ProductView(
        id=uuid.uuid4(),
        slug="tea",
        name_bn="চা",
        name_en=None,
        category_id=uuid.uuid4(),
        category_name="চা",
        short_description=None,
        description=None,
        ingredients=None,
        usage_instructions=None,
        specifications={},
        is_active=True,
        is_archived=True,
        is_featured=False,
        seo_title=None,
        seo_description=None,
        created_at=None,  # type: ignore[arg-type]
        updated_at=None,  # type: ignore[arg-type]
    )
    assert view.is_public is False


def test_a_deactivated_product_is_never_public():
    view = products_service.ProductView(
        id=uuid.uuid4(),
        slug="tea",
        name_bn="চা",
        name_en=None,
        category_id=uuid.uuid4(),
        category_name="চা",
        short_description=None,
        description=None,
        ingredients=None,
        usage_instructions=None,
        specifications={},
        is_active=False,
        is_archived=False,
        is_featured=False,
        seo_title=None,
        seo_description=None,
        created_at=None,  # type: ignore[arg-type]
        updated_at=None,  # type: ignore[arg-type]
    )
    assert view.is_public is False


# ---- the variant update shape ---------------------------------------------------------------


def test_a_variant_update_may_change_nothing():
    request = VariantUpdateRequest()
    assert request.price is None
    assert request.sku is None


def test_the_audit_snapshot_never_holds_a_secret():
    """The product snapshot is what goes into the audit log.

    `write_audit_log` drops the keys that look like secrets, but the snapshot
    itself should never build one in the first place.
    """
    from app.admin.audit import _FORBIDDEN_KEYS
    from app.models.catalog import Product

    product = Product(
        id=uuid.uuid4(),
        slug="asala-tea",
        name_bn="চা",
        name_en="Tea",
        category_id=uuid.uuid4(),
        short_description="একটি পণ্য",
        description="বিস্তারিত",
        ingredients="চা পাতা",
        usage_instructions="গরম পানিতে",
        specifications={"weight": "250g"},
        is_active=True,
        is_featured=False,
        seo_title="চা",
        seo_description="ভালো চা",
    )
    snapshot = products_service._product_snapshot(product)

    assert snapshot["slug"] == "asala-tea"
    assert snapshot["name_bn"] == "চা"
    assert snapshot["specifications"] == {"weight": "250g"}
    # No key that could carry a credential.
    assert not (set(snapshot) & _FORBIDDEN_KEYS)
