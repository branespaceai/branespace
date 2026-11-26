"""Private bearer custody for MCP and typed OAuth; no disclosure authority.

The owning operation must supply exact currentness, an acknowledged dispatch
fence, and durable recipient invalidation. This object never grants, dispatches,
settles, or retries an operation. Its callbacks and private bytes stay in Core.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from threading import current_thread

from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
    CredentialReflectionBlocked,
    CredentialResponseUnavailable,
    require_unreflected_credential_response,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)
from branespace.kernel.domain.tools.remote.catalog import MAX_CATALOG_BYTES
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.response_custody import (
    _TypedResponseCell,
    typed_response_binding,
)
from branespace.plugin_api.runtime.remote_connection_context_v1 import is_http_bearer_credential

MCP_RAW_RESPONSE_LIMIT = 1_048_576
MCP_NORMALIZED_RESPONSE_LIMIT = 6 * MAX_CATALOG_BYTES + 4096
MCP_BEARER_ADMISSION_PROTOCOL = "agent.tool.mcp_bearer_response_admission.v1"
OAUTH_MCP_BEARER_ADMISSION_PROTOCOL = (
    "connection.authorization.oauth.mcp_bearer_response_admission.v1"
)
OAUTH_TYPED_BEARER_ADMISSION_PROTOCOL = (
    "connection.authorization.oauth.typed_bearer_response_admission.v1"
)
_SCAN_BYTES = require_unreflected_credential_response


class _RawAdmission:
    """Identity only. Returning this handle never releases normalized material."""

    __slots__ = ()

    def __repr__(self):
        return "<private raw bearer response admission>"

    def __copy__(self):
        raise CredentialResponseUnavailable

    def __deepcopy__(self, memo):
        raise CredentialResponseUnavailable

    def __reduce_ex__(self, protocol):
        raise CredentialResponseUnavailable


class McpBearerResponseCustody:
    """One exact bearer release, one raw admission, one normalized admission.

    `require_current` must fail until dispatch-marker readback is acknowledged
    and whenever the operation, source, recipient acceptance or fence is stale.
    `invalidate_recipient` must commit the exact reflection fence before it
    returns. A callback failure still makes this custody permanently unusable.
    Typed OAuth's enclosing context may supply `require_local` for its internal
    response scans; that owner retains fresh admission at every public entry,
    vault/transport boundary and settlement. Other consumers keep `require_current`.
    """

    def __init__(
        self,
        *,
        operation_id: str,
        source_binding_digest: str,
        recipient_acceptance_digest: str,
        dispatch_fence_digest: str,
        normalized_limit: int,
        require_current: Callable[[], None],
        read_bearer: Callable[[], SecretValue],
        invalidate_recipient: Callable[[], None],
        credential_revision: int | None = None,
        credential_use_fence_digest: str | None = None,
        access_token_release_seal_digest: str | None = None,
        protected_resource_dispatch_digest: str | None = None,
        require_local: Callable[[], None] | None = None,
        require_scan_lifetime: Callable[[], None] | None = None,
    ):
        try:
            require_correlation_id(operation_id)
            if credential_revision is not None:
                require_digest(credential_use_fence_digest)
                require_digest(access_token_release_seal_digest)
                if protected_resource_dispatch_digest is not None:
                    require_digest(protected_resource_dispatch_digest)
            elif (
                credential_use_fence_digest is not None
                or access_token_release_seal_digest is not None
                or protected_resource_dispatch_digest is not None
            ):
                raise ValueError
            for value in (
                source_binding_digest,
                recipient_acceptance_digest,
                dispatch_fence_digest,
            ):
                require_digest(value)
            if (
                type(normalized_limit) is not int
                or credential_revision is not None
                and (type(credential_revision) is not int or not 1 <= credential_revision < 2**63)
                or not 1 <= normalized_limit <= MCP_NORMALIZED_RESPONSE_LIMIT
                or not all(
                    callable(item) for item in (require_current, read_bearer, invalidate_recipient)
                )
                or require_local is not None
                and (protected_resource_dispatch_digest is None or not callable(require_local))
                or require_scan_lifetime is not None
                and (require_local is not None or not callable(require_scan_lifetime))
            ):
                raise ValueError
        except Exception:
            raise CredentialResponseUnavailable from None
        self._join = {
            "operation_id": operation_id,
            "source_binding_digest": source_binding_digest,
            "recipient_confidentiality_acceptance_digest": recipient_acceptance_digest,
            "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
            "dispatch_fence_digest": dispatch_fence_digest,
            "credential_revision": credential_revision,
        }
        if credential_revision is not None:
            self._join.update(
                credential_use_fence_digest=credential_use_fence_digest,
                access_token_release_seal_digest=access_token_release_seal_digest,
            )
        self._protocol = (
            MCP_BEARER_ADMISSION_PROTOCOL
            if credential_revision is None
            else OAUTH_MCP_BEARER_ADMISSION_PROTOCOL
        )
        if protected_resource_dispatch_digest is not None:
            self._protocol = OAUTH_TYPED_BEARER_ADMISSION_PROTOCOL
            self._join = typed_response_binding(
                operation_id=operation_id,
                source_binding_digest=source_binding_digest,
                recipient_acceptance_digest=recipient_acceptance_digest,
                dispatch_fence_digest=dispatch_fence_digest,
                credential_revision=credential_revision,
                credential_use_fence_digest=credential_use_fence_digest,
                protected_resource_dispatch_digest=protected_resource_dispatch_digest,
                access_token_release_seal_digest=access_token_release_seal_digest,
            )
        self._limit, self._thread = normalized_limit, current_thread()
        self._current, self._read, self._invalidate = (
            require_current,
            read_bearer,
            invalidate_recipient,
        )
        self._local = require_current if require_local is None else require_local
        self._scan_lifetime = require_scan_lifetime
        self._typed_local_release = (
            require_local is not None and protected_resource_dispatch_digest is not None
        )
        self._open, self._released, self._raw_attempted, self._finished = True, False, False, False
        self._private, self._raw, self._raw_digest = None, None, None
        self._prepared = None
        self._typed_cell = _TypedResponseCell(self._join) if self._typed_local_release else None
        self._reflection_blocked = False

    @property
    def reflection_blocked(self) -> bool:
        return self._reflection_blocked

    def release_static_bearer(self, requirement_name: str) -> str:
        if (
            type(requirement_name) is not str
            or requirement_name != "bearer_token"
            or self._join["credential_revision"] is not None
        ):
            self.close()
            raise CredentialResponseUnavailable
        return self._release_bearer()

    def release_oauth_access_token(self) -> str:
        if self._join["credential_revision"] is None:
            self.close()
            raise CredentialResponseUnavailable
        return self._release_bearer()

    def _release_oauth_access_token_from_host_continuation(self) -> str:
        """Internal typed transport only, after its immediate pre-vault admission.

        The enclosing owner freshly checks authority after the actual vault
        access. No public credential accessor or generic MCP consumer uses this.
        """
        if not self._typed_local_release or self._join["credential_revision"] is None:
            self.close()
            raise CredentialResponseUnavailable
        return self._release_bearer(protocol_only=True)

    def _release_bearer(self, *, protocol_only=False) -> str:
        try:
            self._require_live(protocol_only=protocol_only)
            if self._released:
                raise ValueError
            self._released = True
            secret = self._read()
            if type(secret) is not SecretValue:
                raise ValueError
            value = secret.reveal()
            if not is_http_bearer_credential(value):
                raise ValueError
            self._private = value.encode("ascii")
            self._require_live(protocol_only=protocol_only)
            return value
        except Exception:
            self.close()
            raise CredentialResponseUnavailable from None

    def admit_raw(self, response: bytes) -> object:
        try:
            self._begin_response(response)
            if self._raw_attempted or self._private is None:
                raise ValueError
            self._raw_attempted = True
            self._scan(response, MCP_RAW_RESPONSE_LIMIT)
            self._require_live(protocol_only=True)
            self._raw_digest = _bytes_digest(response)
            self._raw = _RawAdmission()
            if self._typed_cell is not None:
                self._typed_cell.bind_raw(self._raw)
            return self._raw
        except CredentialReflectionBlocked:
            raise
        except Exception:
            self.close()
            raise CredentialResponseUnavailable from None

    def admit_normalized(self, response: bytes, *, raw_admission: object) -> str:
        try:
            self._begin_response(response)
            if self._finished or self._raw is None or raw_admission is not self._raw:
                raise ValueError
            self._finished = True
            self._raw = None
            self._scan(response, self._limit)
            self._require_live(protocol_only=True)
            admitted = tool_value_digest(
                self._protocol,
                self._join
                | {
                    "raw_response_digest": self._raw_digest,
                    "normalized_response_digest": _bytes_digest(response),
                },
            )
            return admitted
        except CredentialReflectionBlocked:
            raise
        except Exception:
            raise CredentialResponseUnavailable from None
        finally:
            self.close()

    def prepare_normalized(self, response: bytes, *, raw_admission: object):
        """Compare bounded typed bytes without granting release or invoking a writer."""
        try:
            self._require_live(protocol_only=True)
            if (
                not self._typed_local_release
                or self._finished
                or self._raw is None
                or raw_admission is not self._raw
            ):
                raise CredentialResponseUnavailable
            self._finished = True
            reflected = False
            try:
                require_unreflected_credential_response(
                    private_value=self._private, response=response, maximum_bytes=self._limit
                )
            except CredentialReflectionBlocked:
                reflected = True
            self._require_live(protocol_only=True)
            commitment = tool_value_digest(
                self._protocol,
                self._join
                | {
                    "raw_response_digest": self._raw_digest,
                    "normalized_response_digest": _bytes_digest(response),
                },
            )
            self._prepared = self._typed_cell.prepare(self._raw, commitment, reflected)
            self._reflection_blocked = reflected
            return self._prepared
        except Exception:
            self.close()
            raise CredentialResponseUnavailable from None
        finally:
            self._private = None

    def _begin_response(self, response):
        # The exact bytes scanner has no calls into the provider. The admitted
        # host checks its local lifetime on entry and durable authority at the
        # first observable result (return or reflection-fence mutation).
        if (
            self._scan_lifetime is None
            or type(response) is not bytes
            or require_unreflected_credential_response is not _SCAN_BYTES
            or getattr(self._scan, "__func__", None) is not _SCAN_RESPONSE
        ):
            self._require_live(protocol_only=True)
        else:
            self._require_open()
            if self._scan_lifetime() is not None:
                raise CredentialResponseUnavailable

    def _scan(self, response, limit):
        try:
            require_unreflected_credential_response(
                private_value=self._private, response=response, maximum_bytes=limit
            )
        except CredentialReflectionBlocked:
            try:
                if self._scan_lifetime is not None:
                    self._require_live(protocol_only=True)
                self._reflection_blocked = True
                if self._invalidate() is not None:
                    raise ValueError
            except Exception:
                raise CredentialResponseUnavailable from None
            finally:
                self.close()
            raise CredentialReflectionBlocked from None

    def _require_open(self):
        if (
            not self._open
            or current_thread() is not self._thread
            or self._typed_cell is not None
            and not self._typed_cell.active
        ):
            raise CredentialResponseUnavailable

    def _require_live(self, *, protocol_only=False):
        self._require_open()
        if (self._local if protocol_only else self._current)() is not None:
            raise CredentialResponseUnavailable

    def close(self):
        if self._typed_cell is not None:
            self._typed_cell.close()
        self._open = False
        self._private = self._raw = self._raw_digest = None
        self._prepared = None
        self._current = self._local = self._scan_lifetime = self._read = self._invalidate = None

    def __repr__(self):
        return "<private MCP bearer response custody>"

    def __copy__(self):
        raise CredentialResponseUnavailable

    def __deepcopy__(self, memo):
        raise CredentialResponseUnavailable

    def __reduce_ex__(self, protocol):
        raise CredentialResponseUnavailable


def _bytes_digest(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


_SCAN_RESPONSE = McpBearerResponseCustody._scan
