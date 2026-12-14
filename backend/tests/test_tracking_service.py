"""The public tracking's own rules: the fail-closed check, the projection and the retention.

These are the parts of the tracking that need no database:

* the secret configuration is checked **before** anything else, and a missing
  or unsafe configuration refuses the request;
* the refusal message never carries a secret value;
* the public answer is a projection, and the forbidden fields cannot be in it;
* the retention may never be shorter than the rate-limit window.
"""
import pytest

from app.admin.orders_rules import FORBIDDEN_PUBLIC_FIELDS, PUBLIC_TRACKING_FIELDS, public_projection
from app.tracking import service
from app.tracking_retention import (
    DEFAULT_RETENTION_HOURS,
    MIN_RETENTION_HOURS,
    RetentionError,
    cutoff_for,
    validate_retention_hours,
)
from app.tracking_rules import RATE_LIMIT_WINDOW_MINUTES


# ---------------------------------------------------------------- the fail-closed check


class _Settings:
    """A stand-in for the settings object."""

    def __init__(self, **kwargs):
        self.tracking_hmac_secret = kwargs.get("hmac")
        self.tracking_hmac_secret_previous = kwargs.get("hmac_previous")
        self.tracking_pepper = kwargs.get("pepper")
        self.tracking_pepper_previous = kwargs.get("pepper_previous")
        self.tracking_enabled = kwargs.get("enabled", True)
        self.tracking_retention_hours = kwargs.get("retention_hours", DEFAULT_RETENTION_HOURS)


class _Secret:
    """A stand-in for a `SecretStr`."""

    def __init__(self, value):
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


@pytest.fixture
def settings_override(monkeypatch):
    """Install a settings object and return the setter."""

    def install(**kwargs):
        settings = _Settings(**kwargs)
        monkeypatch.setattr(service, "get_settings", lambda: settings)
        return settings

    return install


def test_a_missing_hmac_secret_is_refused(settings_override):
    settings_override(hmac=None, pepper="pepper-value")
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready()
    assert "ASALA_TRACKING_HMAC_SECRET" in str(caught.value)


def test_an_empty_hmac_secret_is_refused(settings_override):
    settings_override(hmac="   ", pepper="pepper-value")
    with pytest.raises(service.TrackingUnavailable):
        service.assert_secrets_ready()


def test_a_missing_pepper_is_refused(settings_override):
    # The HMAC side is complete, so the pepper is the only thing missing.
    settings_override(hmac="secret-value", hmac_previous="old-secret", pepper=None)
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready()
    assert "ASALA_TRACKING_PEPPER" in str(caught.value)


def test_an_empty_pepper_is_refused(settings_override):
    settings_override(hmac="secret-value", hmac_previous="old-secret", pepper="")
    with pytest.raises(service.TrackingUnavailable):
        service.assert_secrets_ready()


def test_a_new_secret_alone_is_refused_while_old_rows_may_exist(settings_override):
    """The counter-reset bug: NEW alone while OLD rows may exist."""
    settings_override(hmac="new-secret", hmac_previous=None, pepper="new-pepper", pepper_previous=None)
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready(old_rows_may_exist=True)
    assert "ASALA_TRACKING_HMAC_SECRET_PREVIOUS" in str(caught.value)


def test_the_new_and_the_old_secret_together_are_accepted(settings_override):
    settings_override(
        hmac="new-secret",
        hmac_previous="old-secret",
        pepper="new-pepper",
        pepper_previous="old-pepper",
    )
    secret, previous, pepper, previous_pepper = service.assert_secrets_ready(old_rows_may_exist=True)
    assert secret == "new-secret"
    assert previous == "old-secret"
    assert pepper == "new-pepper"
    assert previous_pepper == "old-pepper"


def test_the_new_secret_alone_is_accepted_once_the_old_rows_are_gone(settings_override):
    settings_override(hmac="new-secret", hmac_previous=None, pepper="new-pepper", pepper_previous=None)
    assert service.secrets_are_ready(old_rows_may_exist=False) is True


def test_the_same_secret_in_both_slots_is_refused(settings_override):
    settings_override(hmac="same-secret", hmac_previous="same-secret", pepper="p", pepper_previous="q")
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready()
    assert "same value" in str(caught.value)


def test_the_same_pepper_in_both_slots_is_refused(settings_override):
    settings_override(hmac="s", hmac_previous="t", pepper="same-pepper", pepper_previous="same-pepper")
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready()
    assert "same value" in str(caught.value)


def test_the_refusal_never_carries_a_secret_value(settings_override):
    """The message names the problem, never the value."""
    settings_override(hmac="super-secret-value", hmac_previous=None, pepper="p", pepper_previous=None)
    with pytest.raises(service.TrackingUnavailable) as caught:
        service.assert_secrets_ready()
    assert "super-secret-value" not in str(caught.value)


def test_a_secret_str_is_unwrapped(settings_override):
    settings_override(hmac=_Secret("wrapped-secret"), pepper=_Secret("wrapped-pepper"), hmac_previous="o", pepper_previous="p")
    secret, _previous, pepper, _pp = service.assert_secrets_ready()
    assert secret == "wrapped-secret"
    assert pepper == "wrapped-pepper"


def test_secrets_are_ready_is_false_for_a_missing_secret(settings_override):
    settings_override(hmac=None, pepper="pepper")
    assert service.secrets_are_ready() is False


# ---------------------------------------------------------------- the public answer


def test_the_public_fields_are_the_approved_ones():
    assert "status" in PUBLIC_TRACKING_FIELDS
    assert "items" in PUBLIC_TRACKING_FIELDS
    assert "total" in PUBLIC_TRACKING_FIELDS
    # The private ones are not in the allow-list.
    assert "contact_phone" not in PUBLIC_TRACKING_FIELDS
    assert "gateway_txn_id" not in PUBLIC_TRACKING_FIELDS


def test_the_projection_drops_every_private_field():
    """A field that is not named in the allow-list never leaves."""
    projection = public_projection(
        {
            "order_number": "ASALA-000001",
            "status": "confirmed",
            "contact_phone": "01712345678",
            "ship_address_line": "House 12, Road 5",
            "gateway_txn_id": "TXN123",
            "payer_number_last4": "6789",
            "contact_name": "Rahim Uddin",
        }
    )
    assert projection == {"order_number": "ASALA-000001", "status": "confirmed"}
    for forbidden in FORBIDDEN_PUBLIC_FIELDS:
        assert forbidden not in projection


def test_the_projection_drops_a_field_that_is_not_named_at_all():
    """The allow-list is the filter, not just the deny-list."""
    assert public_projection({"something_new": "value"}) == {}


# ---------------------------------------------------------------- the client address


def test_the_forwarded_header_is_never_trusted():
    """A client-chosen header must not choose the bucket."""
    address = service.client_address_from_request(
        socket_host="203.0.113.5",
        forwarded_header="198.51.100.99",
    )
    assert address == "203.0.113.5"


def test_a_forged_forwarded_header_changes_nothing():
    first = service.client_address_from_request(socket_host="203.0.113.5", forwarded_header="198.51.100.1")
    second = service.client_address_from_request(socket_host="203.0.113.5", forwarded_header="198.51.100.2")
    assert first == second


def test_no_address_at_all_gives_nothing():
    assert service.client_address_from_request(socket_host=None) is None


# ---------------------------------------------------------------- the retention


def test_the_retention_may_never_be_shorter_than_the_window():
    """A row deleted early is a row the counters can no longer see."""
    assert MIN_RETENTION_HOURS * 60 >= RATE_LIMIT_WINDOW_MINUTES


def test_a_retention_below_the_floor_is_refused():
    with pytest.raises(RetentionError):
        validate_retention_hours(0)
    with pytest.raises(RetentionError):
        validate_retention_hours(-1)


def test_a_retention_that_is_not_a_whole_number_is_refused():
    with pytest.raises(RetentionError):
        validate_retention_hours(1.5)  # type: ignore[arg-type]


def test_the_floor_is_accepted():
    assert validate_retention_hours(MIN_RETENTION_HOURS) == MIN_RETENTION_HOURS


def test_the_cutoff_is_the_retention_ago():
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    cutoff = cutoff_for(2, now=now)
    assert cutoff == now - timedelta(hours=2)
