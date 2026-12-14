"""The plain rules of the public order tracking. No database, no framework.

Tracking asks for two things: the order number and the phone number that was
used on the order. Both are checked here, and nothing else is.

The rules, and why they are here:

* **A wrong order number and a wrong phone look the same.** Both answer the
  same generic message, so an order cannot be guessed by comparing the answers.

* **Only a verified phone counts.** The phone is normalised the same way the
  checkout normalises it, so `01712345678`, `+8801712345678` and
  `০১৭১২৩৪৫৬৭৮` are one phone and not three.

* **The identifier is hashed, never stored.** The rate limit counts attempts
  against a hash of the order number and the phone, so the table holds no
  order number and no phone number.

* **The client's address is the socket peer, not a forwarded header.** The
  site is behind Cloudflare and the API is behind Render, so a forwarded
  header would name a proxy and not the customer. `client_address` therefore
  reads the socket address only, and `forwarded_address` is offered for the
  case where a trusted proxy is configured - and it is off by default.

* **A failed attempt is counted; a successful one is not.** Only the failures
  count towards the limit, so a customer who tracked their order twenty times
  with the right details is never locked out.
"""
import hashlib
import hmac
import ipaddress
import re
from dataclasses import dataclass

from app.checkout.phone import mask_phone, normalize_bd_phone

# The order numbers the customer sees: "ASALA-000123".
_ORDER_NUMBER = re.compile(r"^ASALA-([0-9]{6,})$")

# The same limit the checkout uses for the TrxID.
_TRXID = re.compile(r"^[A-Z0-9]{6,20}$")

# The phone the customer types. The checkout allows 6 to 32 characters.
_MAX_PHONE_LENGTH = 32

# The separators a person may type inside the digits of an order number.
_ORDER_DIGIT_SEPARATORS = re.compile(r"[\s\-]")

#: The rate limits. Both are counted on **failed** attempts only.
#:
#: The per-identifier limit is the tighter one: it stops one order number from
#: being guessed, no matter how many addresses the guesses come from. The
#: per-address limit stops one address from spraying many different order
#: numbers.
MAX_FAILURES_PER_IDENTIFIER = 5
MAX_FAILURES_PER_ADDRESS = 100
#: The window both limits count in.
RATE_LIMIT_WINDOW_MINUTES = 15

#: The key used by `identifier_hash` and `order_number_hash` when no secret is
#: passed. It exists only so the unit tests can check the *shape* of a hash
#: without a configured secret. It is a constant in the source, so it is NOT a
#: secret and must never be used to protect real data: the tracking endpoint
#: always passes the configured secret, and fails closed when it is missing.
_UNKEYED_TEST_SECRET = "asala-unkeyed-test-secret-not-for-production"


class TrackingRuleError(ValueError):
    """A tracking request that cannot be accepted. `code` is stable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- the order number


def normalize_order_number(raw: str | None) -> str | None:
    """The bare sequence digits of an order number, or None when it is not one.

    "ASALA-000123" and "ASALA-123" both give "123", because the customer may
    type the number either way and they are the same order. The database stores
    only the digits, so the digits are what the lookup uses.

    The separators are only removed from **inside the digits**. The hyphen in
    the "ASALA-" prefix is part of the number and is never removed.
    """
    if raw is None:
        return None
    text = raw.strip().upper()
    if not text.startswith("ASALA-"):
        return None
    digits = _ORDER_DIGIT_SEPARATORS.sub("", text[len("ASALA-"):])
    if not digits.isdigit() or len(digits) < 6:
        return None
    return str(int(digits))


def format_order_number(sequence_value: str) -> str:
    """The customer-facing form: "123" -> "ASALA-000123"."""
    if not sequence_value.isdigit():
        raise ValueError("order number must be digits")
    return f"ASALA-{int(sequence_value):06d}"


def is_valid_order_number(raw: str | None) -> bool:
    """True when the text looks like an order number."""
    return normalize_order_number(raw) is not None


# ---------------------------------------------------------------- the phone


def normalize_tracking_phone(raw: str | None) -> str | None:
    """The phone of an order, normalised, or None when it is not a number.

    This is the same rule the checkout uses, so the phone that was typed at the
    checkout and the phone that is typed for the tracking are the same string.
    """
    if raw is None:
        return None
    text = raw.strip()
    if len(text) > _MAX_PHONE_LENGTH:
        return None
    return normalize_bd_phone(text)


def mask_tracking_phone(phone: str | None) -> str:
    """The phone as it may be shown: +88017••••678."""
    if not phone:
        return ""
    return mask_phone(phone)


# ---------------------------------------------------------------- the keyed hashes


class TrackingSecretMissing(RuntimeError):
    """Raised when a tracking secret is not configured.

    The tracking endpoint must **fail closed** when a secret is missing: it
    refuses to answer rather than falling back to an unkeyed hash.

    The message never contains a secret.
    """


def require_secret(secret: str | None, name: str) -> str:
    """Return the secret, or refuse.

    A missing or empty secret is a configuration error, not something to work
    around. The caller turns this into a refusal to serve the tracking
    endpoint, so the endpoint fails closed.

    `name` is the variable name, so the operator can see what to set. It is
    never a secret value.
    """
    if secret is None or not secret.strip():
        raise TrackingSecretMissing(f"{name} is not configured")
    return secret


def _hmac_hexdigest(key: str, payload: str) -> str:
    """A keyed HMAC-SHA-256 of one payload, as hex."""
    return hmac.new(key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def identifier_hash(order_number: str, phone: str, secret: str | None = None) -> str:
    """A keyed HMAC of one order number and one phone.

    The rate-limit table holds this and never the order number or the phone.

    **Why a keyed HMAC and not a plain SHA-256.** A plain SHA-256 of an order
    number and a phone is not really a secret: the order numbers are small
    sequential numbers and the phone numbers are Bangladeshi numbers, so both
    spaces are small enough to enumerate. Anyone holding a copy of the table
    could hash every candidate and recover which orders were being looked up.
    An HMAC needs the key, and the key never leaves the server, so the same
    attack does not work.

    The two parts are separated by a newline, so two different pairs can never
    produce the same hash, and the parts are separated by a **label** so that
    the identifier hash can never collide with the order-number hash for the
    same order.
    """
    if secret is None:
        # The callers that write to the table always pass the secret. This
        # fallback keeps the old signature working for the tests that only
        # check the shape of the hash, but it is NOT safe for production use:
        # the tracking endpoint must pass the secret.
        secret = _UNKEYED_TEST_SECRET
    payload = f"identifier\n{order_number}\n{phone}"
    return _hmac_hexdigest(secret, payload)


def order_number_hash(order_number: str, secret: str | None = None) -> str:
    """A keyed HMAC of one order number.

    This is what lets the rows of one order be found without the order number
    ever being stored. It is keyed for the same reason as `identifier_hash`.

    The label differs from the one in `identifier_hash`, so the same order
    number never produces the same digest in the two columns.
    """
    if secret is None:
        secret = _UNKEYED_TEST_SECRET
    payload = f"order-number\n{order_number}"
    return _hmac_hexdigest(secret, payload)


def identifier_hashes(
    order_number: str,
    phone: str,
    secret: str | None,
    previous_secret: str | None = None,
) -> list[str]:
    """Every hash an identifier may be counted under, without duplicates.

    During a key rotation the current secret writes the rows and the previous
    secret reads the old ones, so a guest's counter is never reset. When both
    variables hold the same value the hash would be counted twice, so the list
    is de-duplicated here rather than trusted to the caller.
    """
    current = require_secret(secret, "ASALA_TRACKING_HMAC_SECRET")
    secrets = [current]
    if previous_secret is not None and previous_secret.strip():
        if previous_secret.strip() != current.strip():
            secrets.append(previous_secret)
    hashes = [identifier_hash(order_number, phone, one) for one in secrets]
    unique: list[str] = []
    for one in hashes:
        if one not in unique:
            unique.append(one)
    return unique


def order_number_hashes(
    order_number: str,
    secret: str | None,
    previous_secret: str | None = None,
) -> list[str]:
    """Every hash an order number may be counted under, without duplicates."""
    current = require_secret(secret, "ASALA_TRACKING_HMAC_SECRET")
    secrets = [current]
    if previous_secret is not None and previous_secret.strip():
        if previous_secret.strip() != current.strip():
            secrets.append(previous_secret)
    hashes = [order_number_hash(order_number, one) for one in secrets]
    unique: list[str] = []
    for one in hashes:
        if one not in unique:
            unique.append(one)
    return unique


class TrackingPepperMissing(RuntimeError):
    """Raised when the tracking pepper is not configured.

    The tracking endpoint must **fail closed** when the pepper is missing: it
    refuses to answer rather than falling back to an unpeppered hash. An
    unpeppered SHA-256 of an IPv4 address is fast to compute, and the IPv4
    space is small enough to brute-force from a table dump.

    The message never contains the pepper and never contains the address.
    """


def address_hash(address: str | None, pepper: str) -> str | None:
    """A stable peppered hash of a client address, or None when there is none.

    The pepper is a server-side secret (`ASALA_TRACKING_PEPPER`). It is mixed
    in so that a leaked copy of the rate-limit table cannot be brute-forced
    back into customer addresses. The pepper goes **first**, separated by a
    newline that cannot appear in an address.

    The address itself is never stored, and neither is the pepper.
    """
    if not address:
        return None
    payload = f"{pepper}\n{address.strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def require_pepper(pepper: str | None) -> str:
    """Return the pepper, or refuse.

    A missing or empty pepper is a configuration error, not something to work
    around. The caller turns this into a refusal to serve the tracking
    endpoint, so the endpoint fails closed.
    """
    if pepper is None or not pepper.strip():
        raise TrackingPepperMissing("ASALA_TRACKING_PEPPER is not configured")
    return pepper


def address_hashes(
    address: str | None,
    pepper: str | None,
    previous_pepper: str | None = None,
) -> list[str]:
    """Every hash an address may be counted under, without duplicates.

    During a pepper rotation the current pepper writes the rows and the
    previous pepper reads the old ones, so a guest's counter is never reset
    (§6 of the proposal). When both variables hold the same value the hash
    would be counted twice, so the list is de-duplicated here rather than
    trusted to the caller.
    """
    current = require_pepper(pepper)
    peppers = [current]
    if previous_pepper is not None and previous_pepper.strip():
        if previous_pepper.strip() != current.strip():
            peppers.append(previous_pepper)
    hashes = [address_hash(address, one) for one in peppers]
    unique: list[str] = []
    for one in hashes:
        if one is not None and one not in unique:
            unique.append(one)
    return unique


class TrackingPepperRotationUnsafe(RuntimeError):
    """Raised when the pepper configuration would reset the rate-limit counters.

    The rotation is safe only when the current and the previous pepper are set
    **at the same time**. Deploying the new pepper on its own while rows hashed
    with the old pepper may still exist would make those rows unreadable, and
    every guest's per-address counter would start again from zero. That is the
    gap this class exists to close.

    The message never contains either pepper.
    """


def rotation_readiness(
    pepper: str | None,
    previous_pepper: str | None = None,
    *,
    old_rows_may_exist: bool = True,
) -> tuple[bool, str | None]:
    """Is the pepper configuration safe to serve with?

    Returns `(safe, reason)`. `reason` is None when the configuration is safe,
    and otherwise a short sentence naming the problem (never the peppers).

    The rules, in order:

    1. The current pepper must be present. Otherwise the endpoint fails closed.
    2. While rows hashed with the old pepper may still exist, the previous
       pepper must be set as well. This is the correction to the three-step
       rotation: the new pepper is **never** deployed on its own.
    3. When the previous pepper is set, it must differ from the current one.
       Two identical values would count every failure twice, which would
       silently halve the limit.
    """
    if pepper is None or not pepper.strip():
        return False, "ASALA_TRACKING_PEPPER is not configured"
    if previous_pepper is not None and previous_pepper.strip():
        if previous_pepper.strip() == pepper.strip():
            return False, (
                "ASALA_TRACKING_PEPPER and ASALA_TRACKING_PEPPER_PREVIOUS are the same "
                "value; every failure would be counted twice"
            )
        return True, None
    if old_rows_may_exist:
        return False, (
            "rows hashed with the previous pepper may still exist, so "
            "ASALA_TRACKING_PEPPER_PREVIOUS must be set to the old pepper"
        )
    return True, None


def secret_rotation_readiness(
    secret: str | None,
    previous_secret: str | None = None,
    *,
    old_rows_may_exist: bool = True,
) -> tuple[bool, str | None]:
    """Is the keyed-HMAC configuration safe to serve with?

    The same rules as the pepper rotation, applied to the HMAC secret:

    1. The current secret must be present. Otherwise the endpoint fails
       closed.
    2. While rows hashed with the old secret may still exist, the previous
       secret must be set as well. The new secret is **never** deployed on
       its own.
    3. When the previous secret is set, it must differ from the current one.

    Returns `(safe, reason)`. The reason never contains a secret.
    """
    if secret is None or not secret.strip():
        return False, "ASALA_TRACKING_HMAC_SECRET is not configured"
    if previous_secret is not None and previous_secret.strip():
        if previous_secret.strip() == secret.strip():
            return False, (
                "ASALA_TRACKING_HMAC_SECRET and ASALA_TRACKING_HMAC_SECRET_PREVIOUS are the "
                "same value; every failure would be counted twice"
            )
        return True, None
    if old_rows_may_exist:
        return False, (
            "rows hashed with the previous secret may still exist, so "
            "ASALA_TRACKING_HMAC_SECRET_PREVIOUS must be set to the old secret"
        )
    return True, None


# ---------------------------------------------------------------- the client address


def is_valid_address(value: str | None) -> bool:
    """True when the text is a real IP address.

    The column is an `inet` column, so anything that is not an address would
    be refused by the database. The check happens before the write instead.
    """
    if not value:
        return False
    try:
        ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return True


def socket_address(host: str | None) -> str | None:
    """The address of the socket peer, or None when it is not an address.

    This is the only address the application trusts by default. The site is
    behind Cloudflare and the API is behind Render, so the socket peer is a
    proxy address and not the customer's address. It is still worth counting
    on: it separates the traffic of one proxy from the traffic of another, and
    it never trusts a header that a client could set.
    """
    if not host:
        return None
    candidate = host.strip()
    if candidate.startswith("["):  # an IPv6 address with a port: "[::1]:44321"
        candidate = candidate[1:].split("]", 1)[0]
    elif candidate.count(":") == 1:  # an IPv4 address with a port: "203.0.113.5:44321"
        candidate = candidate.split(":", 1)[0]
    if not is_valid_address(candidate):
        return None
    return candidate


def forwarded_address(header_value: str | None, *, trusted: bool = False) -> str | None:
    """The address a trusted proxy says it received the request from.

    **Off by default, and it stays off until a proxy is configured.** The
    header is set by the client as well, so reading it without a trusted proxy
    in front would let anybody choose the address their attempts are counted
    against - which would let an attacker spread their guesses over a thousand
    made-up addresses and walk straight past the per-address limit.

    When a trusted proxy is configured (`trusted=True`), the **last** address in
    the chain is used, because the trusted proxy appends the address it
    received the request from at the end of the list.
    """
    if not trusted or not header_value:
        return None
    for part in reversed([piece.strip() for piece in header_value.split(",") if piece.strip()]):
        candidate = part.split(":", 1)[0].strip() if part.count(":") == 1 else part.strip()
        if candidate.startswith("[") and "]" in candidate:
            candidate = candidate[1:].split("]", 1)[0]
        if is_valid_address(candidate):
            return candidate
    return None


def effective_client_address(
    *,
    socket_host: str | None,
    forwarded_header: str | None = None,
    trusted_proxy: bool = False,
) -> str | None:
    """The address the rate limit counts against.

    A configured trusted proxy wins, because it is the only one that knows the
    customer's address. Without one, the socket peer is used.
    """
    trusted = forwarded_address(forwarded_header, trusted=trusted_proxy)
    if trusted is not None:
        return trusted
    return socket_address(socket_host)


# ---------------------------------------------------------------- the rate limit


@dataclass(frozen=True)
class RateLimitDecision:
    """What the rate limit decided about one attempt."""

    allowed: bool
    #: The stable code the API answers with when the attempt is refused.
    code: str
    #: How many failures were counted for this identifier.
    identifier_failures: int
    #: How many failures were counted for this address.
    address_failures: int
    #: True when the address count is over its ceiling. The address count is
    #: a MONITORING signal, not a block: the socket peer is a shared Render
    #: proxy address, so a hard block on it would let one attacker disable
    #: tracking for every customer behind that proxy.
    address_over_threshold: bool = False

    @property
    def retry_after_seconds(self) -> int:
        """How long the caller should wait, in seconds."""
        if self.allowed:
            return 0
        return RATE_LIMIT_WINDOW_MINUTES * 60


def is_rate_limited(identifier_failures: int, address_failures: int) -> bool:
    """True when the attempt must be refused.

    **Only the per-identifier limit refuses the attempt.**

    The per-address limit is deliberately NOT a block. The application sits
    behind Render's load balancer, so the socket peer is a **shared Render
    proxy address**: every customer of the shop arrives from the same few
    addresses. A hard block on that address would mean one attacker could
    make 100 failures and then **lock every legitimate customer out of
    tracking their own order**. That is a denial of service that an attacker
    triggers on purpose.

    The address count is still kept, because it is a useful **abuse signal**:
    a burst of failures from one address is worth logging and alerting on. It
    is passed to the caller in `RateLimitDecision.address_over_threshold` so
    it can be recorded, but it never refuses the attempt.

    The per-identifier limit of 5 is the real protection against guessing an
    order, and it does not depend on the address at all.
    """
    return identifier_failures >= MAX_FAILURES_PER_IDENTIFIER


def is_address_over_threshold(address_failures: int) -> bool:
    """True when the address count is over its ceiling.

    This is a **monitoring signal, not a block**. See `is_rate_limited`.
    """
    return address_failures >= MAX_FAILURES_PER_ADDRESS


def decide_rate_limit(identifier_failures: int, address_failures: int) -> RateLimitDecision:
    """The decision for one attempt, given the counts of the failures so far.

    The counts are the number of **failed** attempts in the window. A success
    never counts, so a customer who tracks their order with the right details
    is never locked out.

    Only the per-identifier limit refuses the attempt. The per-address count
    is reported as `address_over_threshold` so it can be monitored, but it
    never blocks: the socket peer is a shared Render proxy address.
    """
    limited = is_rate_limited(identifier_failures, address_failures)
    return RateLimitDecision(
        allowed=not limited,
        code="rate_limited" if limited else "ok",
        identifier_failures=identifier_failures,
        address_failures=address_failures,
        address_over_threshold=is_address_over_threshold(address_failures),
    )


def count_failure(identifier_failures: int, address_failures: int) -> tuple[int, int]:
    """The counts after one more failure."""
    return identifier_failures + 1, address_failures + 1


# ---------------------------------------------------------------- the generic answer


#: The one message a guest gets when the details do not match. A wrong order
#: number, a wrong phone and an order that does not exist all answer this.
GENERIC_TRACKING_MESSAGE = "We could not find an order with these details."

#: The one code that goes with it.
GENERIC_TRACKING_CODE = "order_not_found"


def tracking_not_found() -> tuple[str, str]:
    """The code and the message for a lookup that did not match."""
    return GENERIC_TRACKING_CODE, GENERIC_TRACKING_MESSAGE


def is_trx_id(raw: str | None) -> bool:
    """True when the text looks like a TrxID.

    Only used to keep the tracking answer free of anything that looks like a
    payment credential. A TrxID is never accepted as a tracking secret.
    """
    if raw is None:
        return False
    return bool(_TRXID.match(raw.strip().upper()))


__all__ = [
    "GENERIC_TRACKING_CODE",
    "GENERIC_TRACKING_MESSAGE",
    "MAX_FAILURES_PER_ADDRESS",
    "MAX_FAILURES_PER_IDENTIFIER",
    "RATE_LIMIT_WINDOW_MINUTES",
    "RateLimitDecision",
    "TrackingPepperMissing",
    "TrackingPepperRotationUnsafe",
    "TrackingRuleError",
    "address_hash",
    "address_hashes",
    "identifier_hashes",
    "is_address_over_threshold",
    "count_failure",
    "decide_rate_limit",
    "effective_client_address",
    "format_order_number",
    "forwarded_address",
    "identifier_hash",
    "is_rate_limited",
    "is_trx_id",
    "is_valid_address",
    "is_valid_order_number",
    "mask_tracking_phone",
    "normalize_order_number",
    "normalize_tracking_phone",
    "order_number_hash",
    "order_number_hashes",
    "require_pepper",
    "require_secret",
    "rotation_readiness",
    "secret_rotation_readiness",
    "socket_address",
    "TrackingSecretMissing",
    "tracking_not_found",
]
