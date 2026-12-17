"""Signed, short-lived URLs to the photos stored inline in a contact.

A token signs the contact id and the hash of its photo. It does not give
access to anything else, and it stops working when the photo changes.
"""

import base64
import hashlib
import time
from dataclasses import dataclass

from django.conf import settings
from django.core import signing

_SALT = "core.services.photos"


def photo_hash(photo: str) -> str:
    """The SHA-256 of an inline (data: URI) photo, in hex; else empty."""
    if not photo.startswith("data:"):
        return ""
    return hashlib.sha256(photo.encode()).hexdigest()


def photo_url(photo: str) -> str:
    """The photo when it is an https URL; else empty. The scheme is case-insensitive."""
    return photo if photo[:8].lower() == "https://" else ""


def decode(photo: str) -> tuple[str, bytes]:
    """The content type and the bytes of a valid inline photo."""
    header, _, data = photo.partition(",")
    content_type = header.removeprefix("data:").removesuffix(";base64")
    return content_type, base64.b64decode(data)


class _Signer(signing.TimestampSigner):
    """A signer that rounds its timestamp down to a quarter of the validity.

    A card then shows the same URL for a while, so the browser can use its
    cached copy of the photo. A URL stays valid for at least three quarters
    of ``EXTERNAL_API_PHOTO_URL_MAX_AGE``.
    """

    def timestamp(self) -> str:
        step = max(settings.EXTERNAL_API_PHOTO_URL_MAX_AGE // 4, 1)
        return signing.b62_encode(int(time.time()) // step * step)


@dataclass(frozen=True)
class Grant:
    """What a valid token gives access to."""

    contact_id: str
    photo_hash: str
    seconds_left: int


def sign(contact_id: object, digest: str) -> str:
    """A token for the photo of hash *digest* of the contact *contact_id*."""
    return _Signer(salt=_SALT).sign_object([str(contact_id), digest])


def unsign(token: str) -> Grant | None:
    """The grant of *token*, or None when it is not valid or has expired."""
    signer = _Signer(salt=_SALT)
    max_age = settings.EXTERNAL_API_PHOTO_URL_MAX_AGE
    try:
        contact_id, digest = signer.unsign_object(token, max_age=max_age)
    except signing.BadSignature:
        return None
    signed_at = signing.b62_decode(token.rsplit(signer.sep, 2)[1])
    seconds_left = max(signed_at + max_age - int(time.time()), 0)
    return Grant(contact_id, digest, seconds_left)
