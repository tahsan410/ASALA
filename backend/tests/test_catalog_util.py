from decimal import Decimal

import pytest

from app.catalog.util import (
    MAX_SEARCH_CHARS,
    MAX_SEARCH_TERMS,
    cloudinary_image_url,
    clean_search_text,
    discount_percent,
    escape_like,
    split_terms,
)


def test_clean_search_text_trims_and_collapses_spaces():
    assert clean_search_text("  সিলেটি \t  চা \n") == "সিলেটি চা"


@pytest.mark.parametrize("raw", [None, "", "   ", "\x00\x01"])
def test_clean_search_text_returns_none_when_nothing_is_left(raw):
    assert clean_search_text(raw) is None


def test_clean_search_text_drops_nul_and_control_characters():
    assert clean_search_text("te\x00a\x07") == "tea"


def test_clean_search_text_keeps_bangla_joiners():
    word = "র\u200d্যাব"  # contains a zero-width joiner
    assert clean_search_text(word) == word


def test_clean_search_text_is_cut_to_the_maximum_length():
    assert len(clean_search_text("a" * 500) or "") == MAX_SEARCH_CHARS


def test_split_terms_limits_the_number_of_words():
    terms = split_terms("a b c d e f g")
    assert terms == ["a", "b", "c", "d", "e"]
    assert len(terms) == MAX_SEARCH_TERMS


def test_split_terms_handles_empty_input():
    assert split_terms(None) == []
    assert split_terms("") == []


def test_escape_like_neutralises_wildcards():
    assert escape_like("100%_off\\") == "100\\%\\_off\\\\"


@pytest.mark.parametrize(
    "price,compare,expected",
    [
        ("350", "420", 17),  # 16.67
        ("550", "650", 15),  # 15.38
        ("650", "750", 13),  # 13.33
        ("700", "800", 13),  # exactly 12.5 rounds half up
        ("100", "200", 50),
        ("100", "100", 0),
        ("100", "90", 0),
        ("100", None, 0),
        ("100", "0", 0),
    ],
)
def test_discount_percent(price, compare, expected):
    assert discount_percent(Decimal(price), Decimal(compare) if compare is not None else None) == expected


def test_cloudinary_url_is_built_from_the_public_id():
    url = cloudinary_image_url("qxn2dfxz", "asala/products/tea-tin", 800)
    assert url == "https://res.cloudinary.com/qxn2dfxz/image/upload/f_auto,q_auto,w_800/asala/products/tea-tin"


def test_cloudinary_url_is_none_without_a_cloud_name_or_id():
    assert cloudinary_image_url(None, "a/b", 800) is None
    assert cloudinary_image_url("", "a/b", 800) is None
    assert cloudinary_image_url("qxn2dfxz", None, 800) is None
    assert cloudinary_image_url("qxn2dfxz", "", 800) is None


@pytest.mark.parametrize("bad_id", ["../secret", "/abs/path", "a b", "a//b", "a/../b", "tea?x=1", "https://evil.example/x", "a\\b", "x#y"])
def test_cloudinary_url_rejects_unsafe_public_ids(bad_id):
    assert cloudinary_image_url("qxn2dfxz", bad_id, 800) is None


@pytest.mark.parametrize("bad_cloud", ["Bad Cloud", "a/b", "x", "evil.example.com", "name?x"])
def test_cloudinary_url_rejects_unsafe_cloud_names(bad_cloud):
    assert cloudinary_image_url(bad_cloud, "a/b", 800) is None


def test_cloudinary_url_width_is_kept_in_range():
    assert "w_4000/" in (cloudinary_image_url("qxn2dfxz", "a", 99999) or "")
    assert "w_1/" in (cloudinary_image_url("qxn2dfxz", "a", 0) or "")
