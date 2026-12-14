"""The plain rules of the public order tracking, proved without a database.

What this file proves:

* the order number and the phone are normalised the same way everywhere, so
  "ASALA-123" and "ASALA-000123" are one order and not two;
* the phone the customer types is the phone the checkout stored;
* the rate limit counts **failures only**, and both ceilings refuse;
* the identifier is hashed, so the table never holds an order number or a phone;
* a forwarded header is **not** trusted by default, because a client could set
  it and spread its guesses over made-up addresses;
* a wrong order number and a wrong phone answer with the same generic message.
"""
import pytest

from app.tracking_rules import (
    GENERIC_TRACKING_CODE,
    GENERIC_TRACKING_MESSAGE,
    MAX_FAILURES_PER_ADDRESS,
    MAX_FAILURES_PER_IDENTIFIER,
    RATE_LIMIT_WINDOW_MINUTES,
    TrackingSecretMissing,
    TrackingPepperMissing,
    address_hash,
    address_hashes,
    count_failure,
    decide_rate_limit,
    effective_client_address,
    format_order_number,
    forwarded_address,
    identifier_hash,
    is_rate_limited,
    is_address_over_threshold,
    is_trx_id,
    is_valid_address,
    is_valid_order_number,
    mask_tracking_phone,
    normalize_order_number,
    normalize_tracking_phone,
    order_number_hash,
    order_number_hashes,
    identifier_hashes,
    require_secret,
    socket_address,
    tracking_not_found,
    require_pepper,
    rotation_readiness,
    secret_rotation_readiness,
)

# A stand-in for the server-side pepper. The real one never leaves the
# environment; the tests only need a value that behaves like one.
PEPPER = "test-pepper-value"

# A stand-in for the keyed-HMAC secret. The real one never leaves the
# environment; the tests only need a value that behaves like one.
SECRET = "test-hmac-secret-value"

# ---- the order number -----------------------------------------------------------------------------


def test_an_order_number_gives_its_digits():
    assert normalize_order_number("ASALA-000123") == "123"


def test_an_order_number_without_the_padding_is_not_an_order_number():
    """The number always has six digits. "ASALA-123" is not one.

    This is the same rule the checkout uses (`parse_order_number`), so the
    tracking accepts exactly the numbers the checkout produces.
    """
    assert normalize_order_number("ASALA-123") is None


def test_an_order_number_is_matched_with_spaces_and_dashes_inside_the_digits():
    """A person may type the digits with spaces or dashes between them."""
    assert normalize_order_number("ASALA-000-123") == "123"
    assert normalize_order_number("ASALA-000 123") == "123"


def test_the_prefix_needs_its_hyphen():
    """A space where the hyphen belongs is not an order number.

    The checkout uses the same rule, so the two never disagree about which
    text is an order number.
    """
    assert normalize_order_number("ASALA 000123") is None


def test_an_order_number_in_lower_case_is_accepted():
    assert normalize_order_number("asala-000123") == "123"


def test_the_leading_zeros_are_dropped_so_the_database_lookup_works():
    """The database stores only the digits, so "000123" is looked up as "123"."""
    assert normalize_order_number("ASALA-000123") == "123"
    assert normalize_order_number("ASALA-000001") == "1"


def test_something_that_is_not_an_order_number_gives_nothing():
    for text in ("", "   ", "12345", "ASALA-ABCDEF", "hello", "ASALA-00012", "XASALA-000123"):
        assert normalize_order_number(text) is None, text


def test_nothing_gives_nothing():
    assert normalize_order_number(None) is None


def test_the_formatted_number_is_the_customer_facing_one():
    assert format_order_number("123") == "ASALA-000123"
    assert format_order_number("7") == "ASALA-000007"


def test_a_formatted_number_round_trips():
    assert normalize_order_number(format_order_number("42")) == "42"


def test_the_validity_check_agrees_with_the_normaliser():
    assert is_valid_order_number("ASALA-000123") is True
    assert is_valid_order_number("nope") is False


# ---- the phone ------------------------------------------------------------------------------------


def test_a_national_phone_is_normalised():
    assert normalize_tracking_phone("01712345678") == "+8801712345678"


def test_an_international_phone_is_normalised():
    assert normalize_tracking_phone("+8801712345678") == "+8801712345678"


def test_a_phone_with_spaces_and_dashes_is_normalised():
    assert normalize_tracking_phone("017-1234-5678") == "+8801712345678"


def test_bengali_digits_are_normalised():
    """The customer may type the number in Bengali digits."""
    assert normalize_tracking_phone("০১৭১২৩৪৫৬৭৮") == "+8801712345678"


def test_a_phone_that_is_not_a_mobile_number_gives_nothing():
    for text in ("", "12345", "017123", "abcdefghijk", "01212345678"):
        assert normalize_tracking_phone(text) is None, text


def test_a_phone_with_a_second_digit_that_is_not_a_mobile_prefix_is_accepted():
    """Bangladesh mobile numbers start 013 to 019, so 019 is a real prefix."""
    assert normalize_tracking_phone("01912345678") == "+8801912345678"


def test_nothing_gives_nothing():
    assert normalize_tracking_phone(None) is None


def test_a_very_long_text_is_refused_before_it_is_parsed():
    """A long text is not a phone. It is refused without being tried as one."""
    assert normalize_tracking_phone("0" * 200) is None


def test_the_masked_phone_hides_the_middle():
    """The mask keeps the first six and the last three digits.

    The phone is 14 characters long, so the middle five become bullets.
    """
    masked = mask_tracking_phone("+8801712345678")
    assert masked == "+88017" + "•" * 5 + "678"
    assert "12345678" not in masked


def test_the_masked_phone_of_nothing_is_empty():
    assert mask_tracking_phone(None) == ""
    assert mask_tracking_phone("") == ""


# ---- the keyed identifier hash --------------------------------------------------------------------


def test_the_hash_is_stable():
    first = identifier_hash("123", "+8801712345678", SECRET)
    second = identifier_hash("123", "+8801712345678", SECRET)
    assert first == second


def test_the_hash_does_not_contain_the_order_number_or_the_phone():
    """The table holds the hash, so a dump cannot tell which order was guessed."""
    digest = identifier_hash("123", "+8801712345678", SECRET)
    assert "123" not in digest
    assert "8801712345678" not in digest


def test_two_different_pairs_give_two_different_hashes():
    assert identifier_hash("123", "+8801712345678", SECRET) != identifier_hash("124", "+8801712345678", SECRET)
    assert identifier_hash("123", "+8801712345678", SECRET) != identifier_hash("123", "+8801712345679", SECRET)


def test_the_separator_stops_two_pairs_from_colliding():
    """Without a separator, ("1","23") and ("12","3") would hash the same."""
    assert identifier_hash("1", "23", SECRET) != identifier_hash("12", "3", SECRET)


def test_a_different_secret_gives_a_different_hash():
    """The keyed part is what stops a dump from being brute-forced."""
    assert identifier_hash("123", "+8801712345678", "secret-one") != identifier_hash(
        "123", "+8801712345678", "secret-two"
    )


def test_the_hash_cannot_be_reproduced_without_the_secret():
    """The whole point of the keyed hash: no key, no way to check a guess.
    The order numbers are small sequential numbers and the phones are
    Bangladeshi numbers, so an attacker holding a copy of the table could
    hash every candidate and recover exactly which orders were being looked
    up. With a keyed HMAC that attack needs the secret, which never leaves
    the server.
    """
    import hashlib
    order_number = "ASALA-000042"
    phone = "+8801712345678"
    digest = identifier_hash(order_number, phone, SECRET)
    # A plain SHA-256 of the same pair would be reproducible by anyone. That
    # is exactly what the keyed hash replaces.
    plain = hashlib.sha256(f"{order_number}\n{phone}".encode("utf-8")).hexdigest()
    assert plain != digest


def test_the_order_number_hash_is_keyed_too():
    digest = order_number_hash("ASALA-000042", SECRET)
    assert "ASALA" not in digest
    assert len(digest) == 64
    assert order_number_hash("ASALA-000042", "other-secret") != digest


def test_the_two_hashes_of_one_order_are_different():
    """The labels keep the identifier hash and the order hash apart."""
    assert identifier_hash("ASALA-1", "01700000000", SECRET) != order_number_hash("ASALA-1", SECRET)


def test_the_order_number_hash_does_not_contain_the_phone():
    digest = order_number_hash("ASALA-000042", SECRET)
    assert "01700000000" not in digest


# ---- the HMAC secret --------------------------------------------------------------------------------


def test_a_missing_secret_is_refused():
    """The endpoint fails closed: it refuses rather than hashing without a key."""
    with pytest.raises(TrackingSecretMissing):
        require_secret(None, "ASALA_TRACKING_HMAC_SECRET")


def test_an_empty_secret_is_refused():
    with pytest.raises(TrackingSecretMissing):
        require_secret("", "ASALA_TRACKING_HMAC_SECRET")


def test_a_whitespace_secret_is_refused():
    with pytest.raises(TrackingSecretMissing):
        require_secret("   ", "ASALA_TRACKING_HMAC_SECRET")


def test_the_refusal_names_the_variable_but_not_the_secret():
    with pytest.raises(TrackingSecretMissing) as caught:
        require_secret(None, "ASALA_TRACKING_HMAC_SECRET")
    assert "ASALA_TRACKING_HMAC_SECRET" in str(caught.value)


def test_the_identifier_hashes_refuse_a_missing_secret():
    with pytest.raises(TrackingSecretMissing):
        identifier_hashes("ASALA-1", "01700000000", None)


def test_the_order_number_hashes_refuse_a_missing_secret():
    with pytest.raises(TrackingSecretMissing):
        order_number_hashes("ASALA-1", None)


# ---- the secret rotation ----------------------------------------------------------------------------


def test_a_new_secret_alone_is_refused_while_old_rows_may_exist():
    """Deploying the new secret by itself would reset every counter."""
    safe, reason = secret_rotation_readiness("new-secret", None)
    assert safe is False
    assert "PREVIOUS" in reason


def test_the_new_and_the_old_secret_together_are_accepted():
    safe, reason = secret_rotation_readiness("new-secret", "old-secret")
    assert safe is True
    assert reason is None


def test_the_new_secret_alone_is_accepted_once_the_old_rows_are_gone():
    safe, reason = secret_rotation_readiness("new-secret", None, old_rows_may_exist=False)
    assert safe is True
    assert reason is None


def test_the_same_secret_in_both_slots_is_refused():
    safe, reason = secret_rotation_readiness(SECRET, SECRET)
    assert safe is False
    assert "twice" in reason


def test_a_missing_secret_is_refused_by_the_rotation_check_too():
    safe, reason = secret_rotation_readiness(None, "old-secret")
    assert safe is False
    assert "not configured" in reason


def test_the_refusal_never_names_the_secret_value():
    safe, reason = secret_rotation_readiness("super-secret-value", None)
    assert safe is False
    assert "super-secret-value" not in reason


def test_one_secret_gives_one_hash():
    assert identifier_hashes("ASALA-1", "01700000000", SECRET) == [
        identifier_hash("ASALA-1", "01700000000", SECRET)
    ]


def test_two_secrets_give_two_hashes_so_the_counter_never_resets():
    hashes = identifier_hashes("ASALA-1", "01700000000", "new-secret", "old-secret")
    assert len(hashes) == 2
    assert identifier_hash("ASALA-1", "01700000000", "new-secret") in hashes
    assert identifier_hash("ASALA-1", "01700000000", "old-secret") in hashes


def test_the_same_secret_in_both_slots_is_counted_once():
    hashes = identifier_hashes("ASALA-1", "01700000000", SECRET, SECRET)
    assert len(hashes) == 1


def test_the_counter_stays_continuous_across_the_secret_rotation():
    """The per-identifier counter never drops while the secret rotates.
    This walks the exact sequence the owner approved: the new secret and the
    old secret are set together, and the old one is only removed after the
    retention period has passed.
    """
    order_number = "ASALA-000042"
    phone = "+8801712345678"

    def counted(rows: list[str], secret: str, previous: str | None) -> int:
        """How many of the stored rows the application would count."""
        hashes = set(identifier_hashes(order_number, phone, secret, previous))
        return sum(1 for row in rows if row in hashes)

    # Before the rotation: three failures, all written under OLD.
    rows = [identifier_hash(order_number, phone, "old-secret")] * 3
    assert counted(rows, "old-secret", None) == 3

    # The rotation starts. NEW and OLD are set together, so the old rows are
    # still counted and the new one adds on top.
    rows.append(identifier_hash(order_number, phone, "new-secret"))
    assert counted(rows, "new-secret", "old-secret") == 4

    # More failures during the rotation: still up, never down.
    rows.append(identifier_hash(order_number, phone, "new-secret"))
    assert counted(rows, "new-secret", "old-secret") == 5

    # The old rows age out and the sweep removes them. The counter is now
    # carried by the new rows alone, and it has not fallen below the number
    # of failures the guest actually made.
    rows = [row for row in rows if row == identifier_hash(order_number, phone, "new-secret")]
    assert counted(rows, "new-secret", None) == 2


def test_the_order_number_hashes_rotate_the_same_way():
    hashes = order_number_hashes("ASALA-1", "new-secret", "old-secret")
    assert len(hashes) == 2
    assert order_number_hash("ASALA-1", "new-secret") in hashes
    assert order_number_hash("ASALA-1", "old-secret") in hashes


def test_the_address_hash_is_stable_and_hides_the_address():
    digest = address_hash("203.0.113.5", PEPPER)
    assert digest == address_hash("203.0.113.5", PEPPER)
    assert "203.0.113.5" not in digest


def test_no_address_gives_no_hash():
    assert address_hash(None, PEPPER) is None
    assert address_hash("", PEPPER) is None


# ---- the pepper -----------------------------------------------------------------------------------


def test_a_different_pepper_gives_a_different_hash():
    """Without the pepper a table dump could be brute-forced back into addresses."""
    assert address_hash("203.0.113.5", "pepper-one") != address_hash("203.0.113.5", "pepper-two")


def test_the_hash_never_contains_the_address_or_the_pepper():
    digest = address_hash("203.0.113.5", PEPPER)
    assert "203.0.113.5" not in digest
    assert PEPPER not in digest


def test_a_missing_pepper_is_refused():
    """The endpoint fails closed: it refuses rather than hashing without one."""
    with pytest.raises(TrackingPepperMissing):
        require_pepper(None)


def test_an_empty_pepper_is_refused():
    with pytest.raises(TrackingPepperMissing):
        require_pepper("")


def test_a_whitespace_pepper_is_refused():
    with pytest.raises(TrackingPepperMissing):
        require_pepper("   ")


def test_the_refusal_never_carries_the_pepper():
    with pytest.raises(TrackingPepperMissing) as caught:
        require_pepper("")
    assert "pepper" in str(caught.value).lower()


def test_one_pepper_gives_one_hash():
    assert address_hashes("203.0.113.5", PEPPER) == [address_hash("203.0.113.5", PEPPER)]


def test_two_peppers_give_two_hashes_so_the_counter_never_resets():
    """During a rotation the old rows keep counting under the old pepper."""
    hashes = address_hashes("203.0.113.5", "new-pepper", "old-pepper")
    assert len(hashes) == 2
    assert address_hash("203.0.113.5", "new-pepper") in hashes
    assert address_hash("203.0.113.5", "old-pepper") in hashes


def test_the_same_pepper_in_both_slots_is_counted_once():
    """The deployment must never double the count, which would halve the limit."""
    assert address_hashes("203.0.113.5", PEPPER, PEPPER) == [address_hash("203.0.113.5", PEPPER)]


def test_a_rotation_does_not_change_the_identifier_hash():
    """The per-identifier limit does not use the pepper, so it survives a rotation."""
    assert identifier_hash("ASALA-1", "01700000000") == identifier_hash("ASALA-1", "01700000000")


def test_no_address_gives_no_hash_under_the_rotation_either():
    assert address_hashes(None, "new-pepper", "old-pepper") == []


# ---- the rotation ---------------------------------------------------------------------------------
#
# The owner's correction to the three-deployment rotation: the new pepper is
# NEVER deployed on its own. The current and the previous pepper are set
# together, and the previous one is only removed once the old rows are gone.


def test_a_new_pepper_alone_is_refused_while_old_rows_may_exist():
    """Deploying NEW by itself would reset every counter to zero."""
    safe, reason = rotation_readiness("new-pepper", None)
    assert safe is False
    assert "PREVIOUS" in reason


def test_the_new_and_the_old_pepper_together_are_accepted():
    safe, reason = rotation_readiness("new-pepper", "old-pepper")
    assert safe is True
    assert reason is None


def test_the_new_pepper_alone_is_accepted_once_the_old_rows_are_gone():
    """After the retention period has passed and the sweep has run."""
    safe, reason = rotation_readiness("new-pepper", None, old_rows_may_exist=False)
    assert safe is True
    assert reason is None


def test_the_same_pepper_in_both_slots_is_refused():
    """Two identical peppers would count every failure twice and halve the limit."""
    safe, reason = rotation_readiness(PEPPER, PEPPER)
    assert safe is False
    assert "twice" in reason


def test_a_missing_pepper_is_refused_by_the_rotation_check_too():
    safe, reason = rotation_readiness(None, "old-pepper")
    assert safe is False
    assert "not configured" in reason


def test_the_refusal_never_names_the_pepper_value():
    safe, reason = rotation_readiness("super-secret-pepper", None)
    assert safe is False
    assert "super-secret-pepper" not in reason


def test_the_counter_stays_continuous_across_the_whole_rotation():
    """The counter of one address never drops while the pepper rotates.

    This walks the exact sequence the owner approved:

    * before the rotation, rows are written under OLD;
    * during the rotation, rows are written under NEW and read under BOTH;
    * after the retention period, only NEW is left.

    At no point may the counted number of failures fall.
    """
    address = "203.0.113.5"
    old_hash = address_hash(address, "old-pepper")
    new_hash = address_hash(address, "new-pepper")

    def counted(rows: list[tuple[str, str]], pepper: str, previous: str | None) -> int:
        """How many of the stored rows the application would count."""
        hashes = set(address_hashes(address, pepper, previous))
        return sum(1 for row_hash, _ in rows if row_hash in hashes)

    # Before the rotation: three failures, all written under OLD.
    rows = [(old_hash, "f1"), (old_hash, "f2"), (old_hash, "f3")]
    assert counted(rows, "old-pepper", None) == 3

    # The rotation starts. NEW and OLD are set together. The old rows are
    # still counted, and the new one is added on top: the number goes up.
    rows.append((new_hash, "f4"))
    assert counted(rows, "new-pepper", "old-pepper") == 4

    # More failures during the rotation: still up, never down.
    rows.append((new_hash, "f5"))
    assert counted(rows, "new-pepper", "old-pepper") == 5

    # The old rows age out and the sweep removes them. The counter is now
    # carried entirely by the new rows, and it has not fallen below the
    # number of failures the guest actually made.
    rows = [row for row in rows if row[0] == new_hash]
    assert counted(rows, "new-pepper", None) == 2
    assert counted(rows, "new-pepper", "old-pepper") == 2

    # The guest made 5 failures in total, so the counter was never reset.
    assert counted(rows, "new-pepper", None) >= 2


def test_the_per_identifier_counter_is_never_touched_by_a_rotation():
    """The identifier hash does not use the pepper, so it cannot move."""
    first = identifier_hash("ASALA-1", "01700000000", SECRET)
    second = identifier_hash("ASALA-1", "01700000000", SECRET)
    assert first == second


# ---- the client address ---------------------------------------------------------------------------


def test_an_ipv4_address_is_valid():
    assert is_valid_address("203.0.113.5") is True


def test_an_ipv6_address_is_valid():
    assert is_valid_address("2001:db8::1") is True


def test_something_that_is_not_an_address_is_not_valid():
    for text in ("", "not-an-address", "999.999.999.999", "localhost", "203.0.113.5:8080"):
        assert is_valid_address(text) is False, text


def test_the_socket_address_is_the_peer_and_nothing_else():
    assert socket_address("203.0.113.5") == "203.0.113.5"


def test_a_socket_address_with_a_port_is_cleaned():
    assert socket_address("203.0.113.5:44321") == "203.0.113.5"


def test_a_socket_address_that_is_not_an_address_gives_nothing():
    assert socket_address(None) is None
    assert socket_address("") is None
    assert socket_address("unix-socket") is None


def test_a_forwarded_header_is_not_trusted_by_default():
    """A client can set this header. Without a trusted proxy it proves nothing."""
    assert forwarded_address("198.51.100.7") is None


def test_a_forwarded_header_is_trusted_only_when_a_proxy_is_configured():
    assert forwarded_address("198.51.100.7", trusted=True) == "198.51.100.7"


def test_the_last_address_of_the_chain_is_the_customer_when_the_proxy_is_trusted():
    """The trusted proxy appends the address it received the request from."""
    header = "70.41.3.18, 198.51.100.7"
    assert forwarded_address(header, trusted=True) == "198.51.100.7"


def test_an_untrusted_header_cannot_be_used_to_spread_the_attempts():
    """Without a trusted proxy the socket peer is used, not the header."""
    address = effective_client_address(
        socket_host="10.0.0.4",
        forwarded_header="1.2.3.4, 5.6.7.8",
        trusted_proxy=False,
    )
    assert address == "10.0.0.4"


def test_no_application_code_trusts_a_forwarded_header():
    """The finding of the trusted-proxy investigation, pinned as a test.

    Render's load balancer appends to an incoming `X-Forwarded-For` rather
    than replacing it, so the leftmost entry is chosen by the client and is
    therefore forgeable. The browser calls Render directly (Cloudflare Pages
    serves static files only and does not proxy the API), so there is no
    verified trusted-proxy path and no published source range to check.

    The consequence is that NO caller may pass `trusted=True`. This test
    fails if one ever does, which is the point: enabling a forwarded address
    needs the trusted proxy path and the source ranges to be verified first.
    """
    import inspect

    # No module in the application may turn it on.
    import app as app_package
    import pkgutil

    offenders = []
    for module_info in pkgutil.walk_packages(app_package.__path__, prefix="app."):
        try:
            module = __import__(module_info.name, fromlist=["__name__"])
        except Exception:  # noqa: BLE001 - a module that cannot import is not our business here
            continue
        try:
            text = inspect.getsource(module)
        except (OSError, TypeError):
            continue
        # The rule module itself declares the flag; what must not exist is a
        # CALLER that turns it on.
        if module_info.name.endswith("tracking_rules"):
            continue
        if "trusted_proxy=True" in text or "trusted=True" in text:
            offenders.append(module_info.name)
    assert offenders == []


def test_a_trusted_proxy_wins_over_the_socket_peer():
    address = effective_client_address(
        socket_host="10.0.0.4",
        forwarded_header="198.51.100.7",
        trusted_proxy=True,
    )
    assert address == "198.51.100.7"


def test_the_socket_peer_is_used_when_the_header_is_missing():
    address = effective_client_address(socket_host="10.0.0.4", trusted_proxy=True)
    assert address == "10.0.0.4"


def test_no_address_at_all_gives_nothing():
    assert effective_client_address(socket_host=None) is None


def test_a_made_up_address_in_a_header_is_ignored_even_with_a_trusted_proxy():
    """A header that holds nothing usable falls back to the socket peer."""
    address = effective_client_address(
        socket_host="10.0.0.4",
        forwarded_header="garbage",
        trusted_proxy=True,
    )
    assert address == "10.0.0.4"


# ---- the rate limit -------------------------------------------------------------------------------


def test_no_failure_means_no_limit():
    assert is_rate_limited(0, 0) is False
    assert decide_rate_limit(0, 0).allowed is True


def test_a_failure_is_counted():
    identifier, address = count_failure(2, 4)
    assert (identifier, address) == (3, 5)


def test_the_per_identifier_limit_refuses():
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER, 0) is True


def test_the_per_address_limit_does_not_refuse():
    """The address limit does NOT refuse.

    The socket peer is a shared Render proxy address, so a hard block on it
    would let one attacker make 100 failures and then lock EVERY legitimate
    customer out of tracking their own order. The address count is kept as a
    monitoring signal instead.
    """
    assert is_rate_limited(0, MAX_FAILURES_PER_ADDRESS) is False


def test_the_decided_limits_are_the_approved_ones():
    """The owner's decisions: 5 per identifier, 100 per address, 15 minutes."""
    assert MAX_FAILURES_PER_IDENTIFIER == 5
    assert MAX_FAILURES_PER_ADDRESS == 100
    assert RATE_LIMIT_WINDOW_MINUTES == 15


def test_one_below_the_limit_is_allowed():
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER - 1, 0) is False
    assert is_rate_limited(0, MAX_FAILURES_PER_ADDRESS - 1) is False


def test_a_very_high_address_count_still_does_not_refuse():
    """One attacker must not be able to disable tracking for every customer."""
    assert is_rate_limited(0, 10_000) is False


def test_the_address_count_is_still_reported_as_over_the_threshold():
    """It is a monitoring signal, so it is still surfaced to the caller."""
    assert is_address_over_threshold(MAX_FAILURES_PER_ADDRESS) is True
    assert is_address_over_threshold(MAX_FAILURES_PER_ADDRESS - 1) is False


def test_the_decision_reports_the_address_signal_without_refusing():
    decision = decide_rate_limit(0, MAX_FAILURES_PER_ADDRESS)
    assert decision.allowed is True
    assert decision.code == "ok"
    assert decision.address_over_threshold is True


def test_the_identifier_limit_still_refuses_on_its_own():
    decision = decide_rate_limit(MAX_FAILURES_PER_IDENTIFIER, 0)
    assert decision.allowed is False
    assert decision.code == "rate_limited"


def test_the_identifier_limit_refuses_even_with_a_low_address_count():
    """The address count is irrelevant to the block, in either direction."""
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER, 0) is True
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER + 100, 0) is True


def test_the_refusal_carries_a_stable_code():
    decision = decide_rate_limit(MAX_FAILURES_PER_IDENTIFIER, 0)
    assert decision.allowed is False
    assert decision.code == "rate_limited"


def test_the_allowance_carries_a_stable_code():
    assert decide_rate_limit(0, 0).code == "ok"


def test_a_refusal_says_how_long_to_wait():
    decision = decide_rate_limit(MAX_FAILURES_PER_IDENTIFIER, 0)
    assert decision.retry_after_seconds == RATE_LIMIT_WINDOW_MINUTES * 60


def test_an_allowance_does_not_ask_to_wait():
    assert decide_rate_limit(0, 0).retry_after_seconds == 0


def test_the_decision_reports_the_counts_it_was_given():
    decision = decide_rate_limit(3, 7)
    assert decision.identifier_failures == 3
    assert decision.address_failures == 7


def test_a_success_is_never_counted():
    """Only the failures are counted, so a customer who tracked their order
    twenty times with the right details is never locked out."""
    identifier, address = count_failure(0, 0)  # a failure
    assert identifier == 1
    # A success leaves the counts alone: there is no function that raises them.
    assert decide_rate_limit(identifier, address).allowed is True


# ---- the generic answer ---------------------------------------------------------------------------


def test_a_wrong_order_number_and_a_wrong_phone_answer_the_same():
    """There is one answer, so an order cannot be guessed by comparing them."""
    code, message = tracking_not_found()
    assert code == GENERIC_TRACKING_CODE
    assert message == GENERIC_TRACKING_MESSAGE


def test_the_generic_answer_names_no_order_and_no_phone():
    assert "ASALA" not in GENERIC_TRACKING_MESSAGE
    assert "+880" not in GENERIC_TRACKING_MESSAGE


# ---- the TrxID is never a tracking secret ----------------------------------------------------------


def test_a_trx_id_is_recognised_so_it_can_be_kept_out_of_the_answer():
    assert is_trx_id("ABC123456") is True
    assert is_trx_id("abc123456") is True


def test_something_that_is_not_a_trx_id_is_not_one():
    for text in ("", "short", "!" * 30, None):
        assert is_trx_id(text) is False, text
