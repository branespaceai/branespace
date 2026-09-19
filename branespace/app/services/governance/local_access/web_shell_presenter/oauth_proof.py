"""Verify one exact OAuth review decision against the private live root presenter."""

from __future__ import annotations

import hmac
import time

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_WEB_PROOF_SCHEMA_ID,
    OAuthWebPresenterProof,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.approvals import (
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.web_proof import (
    _PARENT_FIELDS,
)

from .dtos import _timestamp
from .tool_operation_proof import MAX_TOOL_OPERATION_PRESENTER_DECISIONS


def apply_oauth_proof(registry, *, proof, approval, shell_origin, approval_cas):
    """Consume the nonce and perform only the matching approval CAS under the lock.

    The callback must neither reenter this registry nor perform external work.
    Discovery and browser launch occur separately after this call returns.
    """
    from .registry import WebShellPresenterProofRejectedError

    verified = False
    try:
        if (
            type(proof) is not OAuthWebPresenterProof
            or type(approval) not in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval)
            or not callable(approval_cas)
        ):
            raise ValueError
        exact = OAuthWebPresenterProof(proof.payload)
        a = type(approval)(approval.payload)
        v = exact.payload
        with registry._lock:
            now = registry._utc_snapshot()
            # Root session timestamps have whole-second precision. OAuth's
            # exact approval/proof window uses the same wall clock in milliseconds.
            now_ms = time.time_ns() // 1_000_000
            item = registry._active_record(v["presenter_session_id"], now=now)
            nonce = OAUTH_WEB_PROOF_SCHEMA_ID + ":" + v["nonce"]
            if (
                item is None
                or a.payload["state"] != "prepared"
                or a.payload["presenter_origin"] != "local.http"
                or v["approval_record_digest"] != a.digest
                or any(v[k] != a.payload[k] for k in _PARENT_FIELDS)
                or v["host_generation_id"] != registry._host_generation_id
                or not registry._presenter_authority_is_active(item.binding)
                or shell_origin != v["shell_origin"]
                or nonce in item.used_tool_nonces
                or len(item.used_tool_nonces) >= MAX_TOOL_OPERATION_PRESENTER_DECISIONS
                or any(
                    v[k] != getattr(item.binding, k)
                    for k in (
                        "presenter_session_id",
                        "actor_id",
                        "authority_scope",
                        "shell_origin",
                    )
                )
            ):
                raise ValueError
            issued = int(_timestamp("issued_at", item.binding.issued_at).timestamp() * 1000)
            expiry = int(_timestamp("expires_at", item.binding.expires_at).timestamp() * 1000)
            if not (
                max(issued, a.payload["issued_at_epoch_ms"])
                <= v["issued_at_epoch_ms"]
                <= now_ms
                < v["expires_at_epoch_ms"]
                <= min(expiry, a.payload["deadline_epoch_ms"])
            ) or not hmac.compare_digest(
                hmac.digest(bytes(item.key), exact.mac_preimage(), "sha256"),
                bytes.fromhex(v["mac"].removeprefix("hmac-sha256:")),
            ):
                raise ValueError
            item.used_tool_nonces.add(nonce)
            verified = True
            return approval_cas(exact.digest)
    except ValueError, TypeError, KeyError, AttributeError:
        if verified:
            raise
        raise WebShellPresenterProofRejectedError("oauth_presenter_proof_rejected") from None
