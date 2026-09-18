"""Host-private pending bundles in the OS vault; no generic secret lifecycle events."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import parse_qsl

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    PENDING_SCHEMA_ID,
    OAuthPendingAttempt,
    authorization_parameters_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    CALLBACK_SCHEMA_ID,
    OAuthCallbackAdmission,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    parse_protocol_json,
    record,
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthPrivateBrowserParameters,
    _PrivateValue,
)
from branespace.plugin_api.runtime.connection_authorization_v1.token import (
    OAuthPrivateTokenParameters,
)


class OAuthPendingCustodyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_pending_custody_unavailable")


def _sha(value):
    return "sha256:" + hashlib.sha256(value.encode("ascii")).hexdigest()


def _callback_fields(query):
    try:
        if type(query) is not bytes or not 1 <= len(query) <= 65536 or not query.isascii():
            raise OAuthPendingCustodyUnavailable
        raw = query.decode("ascii")
        if re.search(r"%(?![0-9a-fA-F]{2})", raw):
            raise OAuthPendingCustodyUnavailable
        return parse_qsl(
            raw,
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
            max_num_fields=16,
        )
    except Exception:
        raise OAuthPendingCustodyUnavailable from None


def callback_state_digest(query):
    """Lookup only: no state consumption, callback admission, or code access."""
    fields = [v for k, v in _callback_fields(query) if k == "state"]
    if len(fields) != 1 or re.fullmatch(r"[A-Za-z0-9_-]{43}", fields[0]) is None:
        raise OAuthPendingCustodyUnavailable
    return _sha(fields[0])


def validate_response_issuer(pairs, *, recorded_issuer, advertised):
    """RFC 9207 simple-string validation, shared by successful and error callbacks."""
    issuers = [value for key, value in pairs if key == "iss"]
    if (
        len(issuers) > 1
        or advertised is True
        and len(issuers) != 1
        or issuers
        and issuers[0] != recorded_issuer
    ):
        raise OAuthPendingCustodyUnavailable


class OAuthValidatedCallback(_PrivateValue):
    __slots__ = ("admission", "_code")

    def __init__(self, admission, code):
        self.admission, self._code = admission, code

    def token_parameters(self, *, request, material, pending, approval, client_secret):
        code, self._code = self._code, None
        if code is None or self.admission.payload["pending_record_digest"] != pending.digest:
            raise OAuthPendingCustodyUnavailable
        material.require_pending(pending)
        p = approval.payload["parents"]
        r = p["registration_record"]
        return OAuthPrivateTokenParameters(
            request,
            parameters={
                "token_endpoint": p["network_binding"]["endpoints"]["token_endpoint"]["uri"],
                "client_id": r["client_id"],
                "client_secret": client_secret,
                "client_auth_method": r["token_endpoint_auth_method"],
                "resource": r["protected_resource"],
                "scope": " ".join(p["requested_scopes"]),
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": material._verifier,
                "redirect_uri": r["callback_uri"],
            },
        )

    def close(self):
        self._code = None


class OAuthPendingSecrets(_PrivateValue):
    __slots__ = ("_state", "_verifier")

    def __init__(self, state, verifier):
        if any(
            type(v) is not str or re.fullmatch(r"[A-Za-z0-9_-]{43}", v) is None
            for v in (state, verifier)
        ):
            raise OAuthPendingCustodyUnavailable
        self._state, self._verifier = state, verifier

    @property
    def challenge(self):
        return (
            base64.urlsafe_b64encode(hashlib.sha256(self._verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )

    @classmethod
    def prepare(cls, *, operation, approval, generation):
        if type(approval) is not OAuthCeremonyApproval or approval.payload["state"] != "approved":
            raise OAuthPendingCustodyUnavailable
        consumed = approval.transition(expected=approval, successor="consumed")
        material = cls(secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        now = time.time_ns() // 1_000_000
        p, o = consumed.payload["parents"], operation.record.payload
        v = {
            "schema_id": PENDING_SCHEMA_ID,
            "schema_version": 1,
            **{k: o[k] for k in ("operation_id", "authorization_id", "lease_generation")},
            "generation": generation,
            "bundle_revision": o["lease_generation"],
            "approval_id": consumed.payload["approval_id"],
            "approval_record_digest": consumed.digest,
            **{
                k: p[k]
                for k in (
                    "network_binding_digest",
                    "resource_indicator_digest",
                    "resource_endpoint_binding_digest",
                )
            },
            "state_digest": _sha(material._state),
            "pkce_challenge_digest": _sha(material.challenge),
            "issued_at_epoch_ms": now,
            "deadline_epoch_ms": min(now + 600000, o["deadline_epoch_ms"]),
        }
        v["authorization_parameters_digest"] = authorization_parameters_digest(v)
        pending = OAuthPendingAttempt(v)
        pending.require_parents(operation, consumed)
        return material, pending

    def require_pending(self, pending):
        if (
            type(pending) is not OAuthPendingAttempt
            or self._state is None
            or (
                not hmac.compare_digest(_sha(self._state), pending.payload["state_digest"])
                or not hmac.compare_digest(
                    _sha(self.challenge), pending.payload["pkce_challenge_digest"]
                )
            )
        ):
            raise OAuthPendingCustodyUnavailable

    def browser_parameters(self, *, request, pending, approval):
        self.require_pending(pending)
        p = approval.payload["parents"]
        n, r = p["network_binding"], p["registration_record"]
        return OAuthPrivateBrowserParameters(
            request,
            parameters={
                "authorization_endpoint": n["endpoints"]["authorization_endpoint"]["uri"],
                "client_id": r["client_id"],
                "redirect_uri": r["callback_uri"],
                "resource": r["protected_resource"],
                "scope": " ".join(p["requested_scopes"]),
                "state": self._state,
                "code_challenge": self.challenge,
                "code_challenge_method": "S256",
                "response_type": "code",
            },
        )

    def validate_callback(self, *, query, callback_uri, pending, operation, approval):
        """Apply RFC 9207 to the saved server metadata before consuming code or error."""
        try:
            pairs = [
                (k, v)
                for k, v in _callback_fields(query)
                if k in {"iss", "state", "code", "error", "error_description", "error_uri"}
            ]
            r = approval.payload["parents"]["registration_record"]
            server = approval.payload["parents"]["issuer_selection_record"][
                "authorization_server_metadata_record"
            ]["public_document"]
            validate_response_issuer(
                pairs,
                recorded_issuer=r["issuer"],
                advertised=server.get("authorization_response_iss_parameter_supported"),
            )
            if callback_uri != r["callback_uri"]:
                raise OAuthPendingCustodyUnavailable
            self.require_pending(pending)
            if len({k for k, _ in pairs}) != len(pairs) or any(
                k not in {"iss", "state", "code", "error", "error_description", "error_uri"}
                for k, _ in pairs
            ):
                raise OAuthPendingCustodyUnavailable
            fields = dict(pairs)
            state = fields.get("state")
            if type(state) is not str or not hmac.compare_digest(
                state.encode("utf-8"), self._state.encode("ascii")
            ):
                raise OAuthPendingCustodyUnavailable
            code, error = fields.get("code"), fields.get("error")
            if ("code" in fields) == ("error" in fields):
                raise OAuthPendingCustodyUnavailable
            for value in (code,) if code is not None else (error,):
                if (
                    type(value) is not str
                    or not 1 <= len(value) <= 8192
                    or not value.isascii()
                    or any(not 32 <= ord(c) <= 126 for c in value)
                ):
                    raise OAuthPendingCustodyUnavailable
            if code is not None and any(k in fields for k in ("error_description", "error_uri")):
                raise OAuthPendingCustodyUnavailable
            p = pending.payload
            admission = OAuthCallbackAdmission(
                {
                    "schema_id": CALLBACK_SCHEMA_ID,
                    "schema_version": 1,
                    **{
                        k: p[k]
                        for k in (
                            "operation_id",
                            "authorization_id",
                            "lease_generation",
                            "approval_record_digest",
                            "network_binding_digest",
                            "state_digest",
                        )
                    },
                    "pending_record_digest": pending.digest,
                    "issuer_digest": value_digest(
                        "connection.authorization.oauth.issuer.v1", r["issuer"]
                    ),
                    "callback_digest": value_digest(
                        "connection.authorization.oauth.callback_uri.v1", r["callback_uri"]
                    ),
                    "received_at_epoch_ms": time.time_ns() // 1_000_000,
                    "response_kind": "code" if code is not None else "error",
                }
            )
            admission.require_parents(operation, approval, pending)
            return OAuthValidatedCallback(admission, code)
        except Exception:
            raise OAuthPendingCustodyUnavailable from None

    def encode(self, pending):
        self.require_pending(pending)
        return SecretValue(
            json.dumps(
                {
                    "schema_version": 1,
                    "pending_record_digest": pending.digest,
                    "state": self._state,
                    "verifier": self._verifier,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )

    @classmethod
    def decode(cls, value, pending):
        try:
            v = record(
                parse_protocol_json(value.reveal().encode("utf-8"), maximum_bytes=4096),
                frozenset(("schema_version", "pending_record_digest", "state", "verifier")),
            )
            if (
                type(v["schema_version"]) is not int
                or v["schema_version"] != 1
                or v["pending_record_digest"] != pending.digest
            ):
                raise OAuthPendingCustodyUnavailable
            material = cls(v["state"], v["verifier"])
            material.require_pending(pending)
            return material
        except Exception:
            raise OAuthPendingCustodyUnavailable from None

    def close(self):
        self._state = self._verifier = None


class OAuthPrivateVault(_PrivateValue):
    __slots__ = ("_vault",)

    def __init__(self, vault=None):
        self._vault = default_secret_vault_registry() if vault is None else vault

    @staticmethod
    def _reference(connection_id, pending):
        v = pending.payload
        return SecretRef(
            "os",
            f"_oauth.{connection_id}.{v['authorization_id']}.{v['generation']}.pending.{v['bundle_revision']}",
        )

    def write_pending(self, *, connection_id, pending, material, require_current):
        try:
            require_current()
            ref = self._reference(connection_id, pending)
            if self._vault.has_secret(ref):
                raise OAuthPendingCustodyUnavailable
            value = material.encode(pending)
            require_current()
            self._vault.store_secret(ref, value)
            require_current()
            observed = self._vault.read_secret(ref)
            if not hmac.compare_digest(observed.reveal().encode(), value.reveal().encode()):
                raise OAuthPendingCustodyUnavailable
            require_current()
            return self._evidence(pending, "written")
        except Exception:
            raise OAuthPendingCustodyUnavailable from None

    def read_pending(self, *, connection_id, pending, require_current):
        try:
            require_current()
            value = self._vault.read_secret(self._reference(connection_id, pending))
            material = OAuthPendingSecrets.decode(value, pending)
            require_current()
            return material
        except Exception:
            raise OAuthPendingCustodyUnavailable from None

    def delete_pending(self, *, connection_id, pending, require_current):
        try:
            require_current()
            ref = self._reference(connection_id, pending)
            self._vault.delete_secret(ref)
            require_current()
            if self._vault.has_secret(ref):
                raise OAuthPendingCustodyUnavailable
            require_current()
            return self._evidence(pending, "proven_deleted")
        except Exception:
            raise OAuthPendingCustodyUnavailable from None

    @staticmethod
    def _evidence(pending, status):
        # This commits host-observed metadata and a fresh nonce, never secret material.
        return value_digest(
            "connection.authorization.oauth.vault_observation.v1",
            {
                "pending_record_digest": pending.digest,
                "observed_status": status,
                "nonce": secrets.token_hex(32),
            },
        )
