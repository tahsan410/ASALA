"""The Cloudinary client (M5 Gate 1).

The SDK is never called: these tests check the rules that matter - that the
credentials never reach a log, that the public ID is made by the server, and
that a Cloudinary error never carries a secret into an answer.
"""
import logging

import pytest
from pydantic import SecretStr

from app import cloudinary_client
from app.cloudinary_client import CloudinaryFailed, CloudinaryNotConfigured, destroy_image, upload_image


class FakeUploader:
    """A stand-in for cloudinary.uploader."""

    def __init__(self, result=None, error=None):
        self.result = result or {}
        self.error = error
        self.calls = []

    def upload(self, data, **options):
        self.calls.append({"data": data, "options": options})
        if self.error is not None:
            raise self.error
        return self.result

    def destroy(self, public_id, **options):
        self.calls.append({"public_id": public_id, "options": options})
        if self.error is not None:
            raise self.error
        return {"result": "ok"}


@pytest.fixture
def configured(monkeypatch):
    """The SDK is configured with fake credentials and a recorder."""
    uploader = FakeUploader(result={"public_id": "asala/products/a1", "width": 300, "height": 300, "bytes": 100, "format": "png"})
    monkeypatch.setattr(cloudinary_client.cloudinary, "config", lambda **kwargs: None)
    monkeypatch.setattr(cloudinary_client.cloudinary, "uploader", uploader)
    monkeypatch.setattr(
        cloudinary_client,
        "get_settings",
        lambda: _Settings(),
    )
    return uploader


class _Settings:
    cloudinary_api_key = SecretStr("key-123")
    cloudinary_api_secret = SecretStr("secret-456")
    cloudinary_cloud_name = "qxn2dfxz"
    cloudinary_upload_folder = "asala/products"


def test_the_client_refuses_to_work_without_credentials(monkeypatch):
    class NoSettings:
        cloudinary_api_key = None
        cloudinary_api_secret = None
        cloudinary_cloud_name = "qxn2dfxz"
        cloudinary_upload_folder = "asala/products"
    monkeypatch.setattr(cloudinary_client, "get_settings", lambda: NoSettings())
    with pytest.raises(CloudinaryNotConfigured):
        upload_image(b"data", public_id="p1", allowed_formats=["png"])
    with pytest.raises(CloudinaryNotConfigured):
        destroy_image("p1")


def test_the_public_id_is_always_given_by_the_caller(configured):
    upload_image(b"data", public_id="asala/products/mine", allowed_formats=["png"])
    options = configured.calls[0]["options"]
    assert options["public_id"] == "asala/products/mine"
    assert options["use_filename"] is False
    assert options["unique_filename"] is False
    assert options["discard_original_filename"] is True


def test_the_upload_forbids_everything_but_the_given_formats(configured):
    upload_image(b"data", public_id="p1", allowed_formats=["png"])
    options = configured.calls[0]["options"]
    assert options["allowed_formats"] == ["png"]
    assert options["resource_type"] == "image"
    assert options["overwrite"] is False


def test_the_upload_goes_into_the_upload_folder(configured):
    upload_image(b"data", public_id="p1", allowed_formats=["png"])
    assert configured.calls[0]["options"]["folder"] == "asala/products"


def test_a_cloudinary_error_never_carries_a_secret(configured, monkeypatch):
    """The message the client gets must not contain the API secret."""
    configured.error = RuntimeError("secret-456 was refused by the API")
    with pytest.raises(CloudinaryFailed) as caught:
        upload_image(b"data", public_id="p1", allowed_formats=["png"])
    assert "secret-456" not in str(caught.value)


def test_a_failed_upload_is_not_written_to_the_log(configured, monkeypatch, caplog):
    """The log line names the kind of failure, never the secret or the file."""
    configured.error = RuntimeError("secret-456 was refused")
    with caplog.at_level(logging.ERROR, logger="asala.api"):
        with pytest.raises(CloudinaryFailed):
            upload_image(b"data", public_id="p1", allowed_formats=["png"])
    text = caplog.text
    assert "secret-456" not in text
    assert "api_secret" not in text
    assert "RuntimeError" in text


def test_a_failed_destroy_is_not_written_to_the_log(configured, caplog):
    configured.error = RuntimeError("secret-456 was refused")
    with caplog.at_level(logging.ERROR, logger="asala.api"):
        with pytest.raises(CloudinaryFailed):
            destroy_image("asala/products/a1")
    text = caplog.text
    assert "secret-456" not in text
    assert "api_secret" not in text


def test_a_destroy_uses_the_image_resource_type(configured):
    destroy_image("asala/products/a1")
    assert configured.calls[0]["public_id"] == "asala/products/a1"
    assert configured.calls[0]["options"]["resource_type"] == "image"


def test_an_upload_without_a_public_id_is_a_failure(configured):
    configured.result = {"public_id": ""}
    with pytest.raises(CloudinaryFailed):
        upload_image(b"data", public_id="p1", allowed_formats=["png"])
