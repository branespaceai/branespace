"""One-use public-client setup review proof, using the existing private presenter."""

import hmac
import time

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_PROOF,
    OAuthClientSetupProof,
)

from .dtos import _timestamp
from .tool_operation_proof import MAX_TOOL_OPERATION_PRESENTER_DECISIONS


def apply_client_setup_proof(registry, *, proof, setup, shell_origin, approval_cas):
    from .registry import WebShellPresenterProofRejectedError

    verified = False
    try:
        exact = OAuthClientSetupProof(proof)
        v, a = exact.payload, setup.payload
        with registry._lock:
            now = time.time_ns() // 1_000_000
            item = registry._active_record(v["presenter_session_id"], now=registry._utc_snapshot())
            nonce = SETUP_PROOF + ":" + v["nonce"]
            if (
                item is None
                or a["state"] not in ("metadata_review", "registration_review")
                or v["operation_id"] != a["id"]
                or v["record_digest"] != setup.digest
                or v["rendering_digest"] != setup.rendering_digest
                or any(
                    v[k] != a[k] for k in ("presenter_session_id", "host_generation_id", "nonce")
                )
                or v["host_generation_id"] != registry._host_generation_id
                or not registry._presenter_authority_is_active(item.binding)
                or v["shell_origin"] != shell_origin
                or item.binding.shell_origin != shell_origin
                or item.binding.actor_id != "local.node.operator"
                or nonce in item.used_tool_nonces
                or len(item.used_tool_nonces) >= MAX_TOOL_OPERATION_PRESENTER_DECISIONS
            ):
                raise ValueError
            start = int(_timestamp("issued_at", item.binding.issued_at).timestamp() * 1000)
            end = int(_timestamp("expires_at", item.binding.expires_at).timestamp() * 1000)
            if (
                not max(start, a["issued_at_epoch_ms"])
                <= v["issued_at_epoch_ms"]
                <= now
                < v["expires_at_epoch_ms"]
                <= min(end, a["deadline_epoch_ms"])
            ):
                raise ValueError
            if not hmac.compare_digest(
                hmac.digest(bytes(item.key), exact.mac_preimage(), "sha256"),
                bytes.fromhex(v["mac"][12:]),
            ):
                raise ValueError
            item.used_tool_nonces.add(nonce)
            verified = True
            return approval_cas(exact.digest, v["decision"])
    except ValueError, TypeError, KeyError, AttributeError:
        if verified:
            raise
        raise WebShellPresenterProofRejectedError("client_setup_proof_rejected") from None
