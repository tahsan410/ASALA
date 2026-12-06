"""Pure rules of checkout: phone numbers, advance payment, TrxID, charges, fingerprints, order numbers."""
from decimal import Decimal

import pytest

from app.checkout.phone import mask_phone, normalize_bd_phone
from app.checkout.rules import (
    PaymentRuleError,
    clean_text,
    delivery_charge,
    format_order_number,
    mask_trx_id,
    normalize_trx_id,
    parse_order_number,
    plan_advance,
    request_fingerprint,
)

D = Decimal


# ---- phone ------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "raw",
    [
        "01712345678",
        "017-1234-5678",
        "017 1234 5678",
        "+8801712345678",
        "8801712345678",
        "008801712345678",
        "+880 1712-345678",
        "(017) 12345678",
        "০১৭১২৩৪৫৬৭৮",  # Bengali digits
        "+৮৮০১৭১২৩৪৫৬৭৮",
        "  01712345678  ",
    ],
)
def test_phone_is_normalised_to_plus_880(raw):
    assert normalize_bd_phone(raw) == "+8801712345678"


@pytest.mark.parametrize("operator", ["013", "014", "015", "016", "017", "018", "019"])
def test_every_mobile_operator_prefix_is_accepted(operator):
    assert normalize_bd_phone(f"{operator}12345678") == f"+880{operator[1:]}12345678"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "123",
        "0171234567",  # one digit short
        "017123456789",  # one digit too many
        "01212345678",  # 012 is not a mobile prefix
        "01012345678",
        "+8801212345678",
        "+8811712345678",  # wrong country code
        "+88017123456789",
        "abc",
        "01712-34567x",
        "+1 202 555 0100",
        "0171234567a",
        "+8801712345678 extra",
    ],
)
def test_invalid_phone_numbers_are_rejected(raw):
    assert normalize_bd_phone(raw) is None


def test_phone_mask_hides_the_middle():
    assert mask_phone("+8801712345678") == "+88017•••••678"
    assert "2345" not in mask_phone("+8801712345678")


# ---- delivery charge --------------------------------------------------------------------------

def test_charge_is_the_zone_charge_unless_a_free_delivery_threshold_is_reached():
    assert delivery_charge(D("60"), None, D("5000")) == D("60")
    assert delivery_charge(D("60"), D("1000"), D("999.99")) == D("60")
    assert delivery_charge(D("60"), D("1000"), D("1000")) == D("0.00")
    assert delivery_charge(D("110"), D("1000"), D("2000")) == D("0.00")


# ---- advance payment --------------------------------------------------------------------------

def _plan(method, charge, advance_method=None, trx="ABC123XYZ9", last4=None):
    return plan_advance(payment_method=method, advance_method=advance_method, trx_id=trx, payer_last4=last4, delivery_charge_amount=D(charge))


def test_bpatc_cod_needs_no_advance_and_no_payment_record():
    plan = plan_advance(payment_method="cod", advance_method=None, trx_id=None, payer_last4=None, delivery_charge_amount=D("0"))
    assert plan.advance_required == 0 and plan.advance_method is None and not plan.needs_payment_record


@pytest.mark.parametrize("charge", ["60", "110"])
def test_cod_outside_bpatc_needs_the_delivery_charge_in_advance(charge):
    plan = _plan("cod", charge, advance_method="bkash")
    assert plan.advance_required == D(charge)
    assert plan.advance_method == "bkash" and plan.trx_id == "ABC123XYZ9" and plan.needs_payment_record


@pytest.mark.parametrize("method", ["bkash", "nagad"])
@pytest.mark.parametrize("charge", ["60", "110"])
def test_bkash_and_nagad_need_the_delivery_charge_in_advance(method, charge):
    plan = _plan(method, charge)
    assert plan.advance_required == D(charge) and plan.advance_method == method


@pytest.mark.parametrize("method", ["bkash", "nagad"])
def test_bkash_or_nagad_with_a_zero_charge_creates_no_payment(method):
    plan = plan_advance(payment_method=method, advance_method=None, trx_id=None, payer_last4=None, delivery_charge_amount=D("0"))
    assert not plan.needs_payment_record


def test_missing_trx_id_is_refused_when_an_advance_is_required():
    for method, advance_method in (("bkash", None), ("nagad", None), ("cod", "nagad")):
        with pytest.raises(PaymentRuleError) as caught:
            _plan(method, "60", advance_method=advance_method, trx=None)
        assert caught.value.code == "payment_details_required"


def test_cod_with_an_advance_must_say_how_the_advance_was_sent():
    with pytest.raises(PaymentRuleError) as caught:
        _plan("cod", "60", advance_method=None)
    assert caught.value.code == "payment_details_required"


def test_advance_method_must_match_bkash_or_nagad_choice():
    with pytest.raises(PaymentRuleError) as caught:
        _plan("bkash", "60", advance_method="nagad")
    assert caught.value.code == "payment_details_invalid"
    assert _plan("bkash", "60", advance_method="bkash").advance_method == "bkash"


def test_payment_details_are_refused_when_no_advance_is_needed():
    for kwargs in ({"trx": "ABC123XYZ9"}, {"trx": None, "advance_method": "bkash"}, {"trx": None, "last4": "1234"}):
        with pytest.raises(PaymentRuleError) as caught:
            _plan("cod", "0", **kwargs)
        assert caught.value.code == "payment_not_required"


def test_unknown_payment_method_is_refused():
    with pytest.raises(PaymentRuleError):
        _plan("card", "60")


# ---- TrxID ------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [("abc123xyz9", "ABC123XYZ9"), ("  8N7A6D5E4C ", "8N7A6D5E4C"), ("ABCDEF", "ABCDEF")])
def test_trx_id_is_upper_cased(raw, expected):
    assert normalize_trx_id(raw) == expected


@pytest.mark.parametrize("raw", ["", "ABC", "A" * 21, "ABC-123456", "ABC 123456", "টাকা১২৩৪৫৬", "ABC123;DROP"])
def test_bad_trx_ids_are_rejected(raw):
    assert normalize_trx_id(raw) is None


def test_trx_id_is_masked_for_display():
    assert mask_trx_id("8N7A6D5E4C") == "••••••5E4C"
    assert mask_trx_id("ABCDEF").endswith("CDEF")


# ---- text, fingerprint, order number ----------------------------------------------------------

def test_clean_text():
    assert clean_text("  রহিম \t উদ্দিন \n") == "রহিম উদ্দিন"
    assert clean_text("a\x00b") == "ab"
    assert clean_text("   ") is None and clean_text(None) is None


def test_fingerprint_is_stable_and_sensitive():
    a = {"b": 2, "a": [1, {"y": 1, "x": 2}], "n": "বাংলা"}
    b = {"n": "বাংলা", "a": [1, {"x": 2, "y": 1}], "b": 2}
    assert request_fingerprint(a) == request_fingerprint(b)
    assert request_fingerprint(a) != request_fingerprint({**a, "b": 3})
    assert len(request_fingerprint(a)) == 64


def test_order_number_format():
    assert format_order_number("1") == "ASALA-000001"
    assert format_order_number("123") == "ASALA-000123"
    assert format_order_number("1234567") == "ASALA-1234567"
    with pytest.raises(ValueError):
        format_order_number("12a")


def test_order_number_round_trip():
    assert parse_order_number("ASALA-000123") == "123"
    assert parse_order_number(" asala-000123 ") == "123"
    assert parse_order_number("ASALA-12") is None
    assert parse_order_number("123") is None
    assert parse_order_number("ASALA-000123; DROP") is None
