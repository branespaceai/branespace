"""Strict qualified ECDSA P-256 verifier for durable browser bindings."""

from __future__ import annotations

import base64
import binascii
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

P256_ORDER = int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)
P256_SPKI_BYTES = 91
P256_P1363_SIGNATURE_BYTES = 64

_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$", re.ASCII)


class BrowserBindingProofInvalidError(ValueError):
    """A public verifier, signature, or its canonical encoding is invalid."""


def encode_canonical_base64url(value: bytes) -> str:
    if type(value) is not bytes or not value:
        raise ValueError("binary value must be non-empty bytes.")
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode_canonical_base64url(value: object, *, maximum_bytes: int = 16_384) -> bytes:
    if (
        type(value) is not str
        or not value
        or len(value) > maximum_bytes * 2
        or _BASE64URL.fullmatch(value) is None
    ):
        raise BrowserBindingProofInvalidError("proof encoding is invalid.")
    padding = "=" * ((4 - len(value) % 4) % 4)
    try:
        decoded = base64.b64decode(value + padding, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BrowserBindingProofInvalidError("proof encoding is invalid.") from exc
    if not decoded or len(decoded) > maximum_bytes or encode_canonical_base64url(decoded) != value:
        raise BrowserBindingProofInvalidError("proof encoding is invalid.")
    return decoded


def canonical_p256_spki(value: object) -> bytes:
    encoded = decode_canonical_base64url(value, maximum_bytes=P256_SPKI_BYTES)
    if len(encoded) != P256_SPKI_BYTES:
        raise BrowserBindingProofInvalidError("public verifier is invalid.")
    try:
        public_key = serialization.load_der_public_key(encoded)
    except (TypeError, ValueError) as exc:
        raise BrowserBindingProofInvalidError("public verifier is invalid.") from exc
    if not isinstance(public_key, ec.EllipticCurvePublicKey) or not isinstance(
        public_key.curve, ec.SECP256R1
    ):
        raise BrowserBindingProofInvalidError("public verifier is invalid.")
    canonical = public_key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    if canonical != encoded:
        raise BrowserBindingProofInvalidError("public verifier is invalid.")
    return encoded


def verify_p256_p1363_signature(
    *,
    public_spki_base64url: object,
    signing_input: bytes,
    signature_base64url: object,
) -> None:
    if type(signing_input) is not bytes or not signing_input:
        raise BrowserBindingProofInvalidError("proof is invalid.")
    encoded_spki = canonical_p256_spki(public_spki_base64url)
    signature = decode_canonical_base64url(
        signature_base64url,
        maximum_bytes=P256_P1363_SIGNATURE_BYTES,
    )
    if len(signature) != P256_P1363_SIGNATURE_BYTES:
        raise BrowserBindingProofInvalidError("proof is invalid.")
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    if not 1 <= r < P256_ORDER or not 1 <= s < P256_ORDER:
        raise BrowserBindingProofInvalidError("proof is invalid.")
    try:
        public_key = serialization.load_der_public_key(encoded_spki)
        assert isinstance(public_key, ec.EllipticCurvePublicKey)
        public_key.verify(
            encode_dss_signature(r, s),
            signing_input,
            ec.ECDSA(hashes.SHA256()),
        )
    except (InvalidSignature, TypeError, ValueError) as exc:
        raise BrowserBindingProofInvalidError("proof is invalid.") from exc


__all__ = (
    "P256_ORDER",
    "P256_P1363_SIGNATURE_BYTES",
    "P256_SPKI_BYTES",
    "BrowserBindingProofInvalidError",
    "canonical_p256_spki",
    "decode_canonical_base64url",
    "encode_canonical_base64url",
    "verify_p256_p1363_signature",
)
