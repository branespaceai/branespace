"""Closed Web review proof metadata. Decoding grants no presenter or effect authority."""

from __future__ import annotations

import re
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from ._values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    text,
    value_digest,
)


def _presenter_text(value, maximum):
    value = text(value, maximum)
    if value != value.strip() or "\x00" in value:
        raise ValueError
    return value


def _shell_origin(value):
    value = _presenter_text(value, 255)
    match = re.fullmatch(r"https?://(?:127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})", value)
    if match is None or int(match.group(1)) > 65535:
        raise ValueError


def _mac(value):
    if type(value) is not str or re.fullmatch(r"hmac-sha256:[0-9a-f]{64}", value) is None:
        raise ValueError


OAUTH_WEB_PROOF_SCHEMA_ID = "connection.authorization.oauth.web_shell_presenter_proof.v1"
_PARENT_FIELDS = frozenset(
    (
        "phase",
        "approval_id",
        "operation_id",
        "authorization_id",
        "challenge_id",
        "trusted_rendering_digest",
        "options_snapshot_id",
        "options_snapshot_digest",
        "presenter_session_id",
        "nonce",
    )
)
_FIELDS = _PARENT_FIELDS | {
    "schema_id",
    "schema_version",
    "approval_record_digest",
    "decision",
    "fingerprint",
    "host_generation_id",
    "actor_id",
    "authority_scope",
    "shell_origin",
    "issued_at_epoch_ms",
    "expires_at_epoch_ms",
    "mac",
}


@dataclass(frozen=True, slots=True, repr=False)
class OAuthWebPresenterProof:
    payload: object

    def __post_init__(self):
        try:
            v = record(bounded_value(self.payload, maximum_bytes=16_384), _FIELDS)
            if (
                v["schema_id"] != OAUTH_WEB_PROOF_SCHEMA_ID
                or type(v["schema_version"]) is not int
                or v["schema_version"] != 1
                or v["phase"] not in ("metadata_discovery", "browser_ceremony")
                or v["decision"] not in ("approve", "deny")
                or type(v["nonce"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", v["nonce"]) is None
            ):
                raise ValueError
            for key in (
                "approval_id",
                "operation_id",
                "authorization_id",
                "challenge_id",
                "options_snapshot_id",
                "presenter_session_id",
                "host_generation_id",
            ):
                identity(v[key])
            for key in (
                "approval_record_digest",
                "trusted_rendering_digest",
                "options_snapshot_digest",
            ):
                digest(v[key])
            if v["fingerprint"] != v["trusted_rendering_digest"].removeprefix("sha256:")[:16]:
                raise ValueError
            _presenter_text(v["actor_id"], 255)
            _presenter_text(v["authority_scope"], 8192)
            _shell_origin(v["shell_origin"])
            _mac(v["mac"])
            for key in ("issued_at_epoch_ms", "expires_at_epoch_ms"):
                if type(v[key]) is not int or not 0 < v[key] <= 2**53 - 1:
                    raise ValueError
            if not 0 < v["expires_at_epoch_ms"] - v["issued_at_epoch_ms"] <= 120_000:
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise OAuthContractValidationError("oauth_presenter_proof_invalid") from None
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=16_384))

    def mac_preimage(self):
        return (OAUTH_WEB_PROOF_SCHEMA_ID + "\0").encode("ascii") + canonical_json_bytes(
            {k: v for k, v in self.payload.items() if k != "mac"}
        )

    @property
    def digest(self):
        return value_digest(OAUTH_WEB_PROOF_SCHEMA_ID + ".digest", self.payload)

    def __repr__(self):
        return "<OAuthWebPresenterProof material=redacted>"
