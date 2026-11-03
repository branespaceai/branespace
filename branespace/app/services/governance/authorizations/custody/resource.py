"""Shared single-request transport and response custody for two typed OAuth lanes."""

import hashlib
import time
from threading import get_ident

from branespace.app.runtime.oauth.resource_http import prepare_oauth_resource_address
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1._private import _PrivateValue


class TypedResourceOAuthUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("typed_resource_oauth_unavailable")


class ProtectedResourceOAuthContext(_PrivateValue):
    """Private host base; each concrete owner supplies its exact durable journal checks."""

    def _initialize(
        self,
        *,
        authorization,
        runtime_scope,
        resolver,
        vault,
        commitments,
        operation_id,
        deadline_ns,
        fences,
    ):
        self._authorization, self._scope, self._resolver, self._vault = (
            authorization,
            runtime_scope,
            resolver,
            vault,
        )
        self._commitments, self._operation_id, self._deadline_ns, self._fences = (
            commitments,
            operation_id,
            deadline_ns,
            fences,
        )
        self._thread, self._open, self._provider_open = get_ident(), True, True
        self._attempted = self._acknowledged = self._consumed = self._admitted = False
        self._address = self._bearer = self._dispatch = self._raw = self._raw_digest = None
        self._require_after_owned_transition()

    def _require_after_owned_transition(self):
        self._require_current()

    def _require_address_preparation_current(self):
        self._require_current()

    def _require_transport_local(self):
        self._require_current()

    def _require_transport_token_entry(self):
        self._require_provider()

    def _require_vault_entry(self):
        self._require_current()

    def _release_custodied_bearer(self):
        return self._bearer.release_oauth_access_token()

    def _require_local(self):
        """Check private protocol lifetime without admitting a new effect.

        Concrete owners also check their in-memory invocation/seal. Public
        context entries, vault reads and transport boundaries still acquire
        current durable authority through ``_require_current``.
        """
        if (
            not self._open
            or get_ident() != self._thread
            or time.monotonic_ns() >= self._deadline_ns
        ):
            raise TypedResourceOAuthUnavailable
        self._scope._run_while_active(lambda: None)

    def _require_provider(self):
        self._require_current()
        if not self._provider_open:
            raise TypedResourceOAuthUnavailable

    @property
    def endpoint_projection(self):
        self._require_provider()
        return self._authorization.origin.oauth_endpoint_projection

    def mark_protected_resource_dispatch_started(self, canonical_target, request_commitment_digest):
        try:
            self._require_provider()
            if self._attempted:
                raise TypedResourceOAuthUnavailable
            self._attempted = True
            remaining = self._deadline_ns - time.monotonic_ns()
            self._address = prepare_oauth_resource_address(
                operation_id=self._operation_id,
                endpoint=self._authorization.origin.oauth_endpoint_projection.payload["endpoint"],
                target=canonical_target,
                request_digest=request_commitment_digest,
                deadline_epoch_ms=(time.time_ns() + remaining) // 1_000_000,
                resolver=self._resolver,
                require_current=self._require_current,
                require_preparation_current=self._require_address_preparation_current,
                require_local=self._require_transport_local,
                consume_address=self._consume_address,
                read_access_token=self._read_access_token_for_transport,
                receive_response=self._receive_response,
            )
            # Preparation has just performed its independent post-DNS admission.
            # Building the same dispatch record needs only the exact local owner.
            self._require_local()
            b = self._commitments
            record = {
                "schema_id": "connection.authorization.oauth.protected_resource_dispatch.v1",
                "schema_version": 1,
                "target_digest": value_digest(
                    "connection.authorization.oauth.protected_resource_target.v1",
                    {"target": canonical_target},
                ),
                "request_commitment_digest": request_commitment_digest,
                "approved_address_binding_digest": self._address._prepared_binding_digest(),
                "compatibility_digest": b["oauth_protected_resource_compatibility_digest"],
                "network_policy_digest": b["oauth_protected_resource_network_policy_digest"],
                "bearer_response_guard_digest": b["bearer_response_guard_digest"],
                "recipient_confidentiality_acceptance_digest": b[
                    "recipient_confidentiality_acceptance_digest"
                ],
            }
            self._dispatch = self._mark_dispatch(record)
            if (
                self._dispatch is None
                or self._dispatch.get("protected_resource_dispatch") != record
            ):
                raise TypedResourceOAuthUnavailable
            self._acknowledged = True
            self._require_after_owned_transition()
            self._bearer = McpBearerResponseCustody(
                operation_id=self._operation_id,
                source_binding_digest=self._authorization.origin.consumer_digest,
                recipient_acceptance_digest=b["recipient_confidentiality_acceptance_digest"],
                dispatch_fence_digest=self._dispatch["dispatch_fence_digest"],
                protected_resource_dispatch_digest=value_digest(
                    "connection.authorization.oauth.protected_resource_dispatch.v1", record
                ),
                normalized_limit=6 * MAX_RESULT_BYTES + 4096,
                require_current=self._require_current,
                require_local=self._require_local,
                read_bearer=self._read_bearer,
                invalidate_recipient=self._invalidate_recipient,
                **self._fences,
            )
            return self._address
        except BaseException:
            self.close()
            raise TypedResourceOAuthUnavailable from None

    def _consume_address(self, address, binding_digest):
        # The host transport just admitted current authority after DNS. No
        # callback or effect separates that check from this private transition.
        self._require_local()
        if (
            not self._provider_open
            or not self._acknowledged
            or self._consumed
            or address is not self._address
            or binding_digest
            != self._dispatch["protected_resource_dispatch"]["approved_address_binding_digest"]
        ):
            self.close()
            raise TypedResourceOAuthUnavailable
        self._consumed = True

    def require_access_token(self):
        try:
            self._require_provider()
            return self._take_access_token()
        except BaseException:
            self.close()
            raise TypedResourceOAuthUnavailable from None

    def _read_access_token_for_transport(self):
        try:
            self._require_transport_token_entry()
            return self._take_access_token()
        except BaseException:
            self.close()
            raise TypedResourceOAuthUnavailable from None

    def _take_access_token(self):
        self._require_local()
        if not self._provider_open or not self._consumed or self._bearer is None:
            raise TypedResourceOAuthUnavailable
        return self._release_custodied_bearer()

    def _read_bearer(self):
        self._require_local()
        material = OAuthCredentialVault(self._vault).read_candidate(
            connection_id=self._authorization.origin.connection_id,
            metadata=self._authorization.metadata,
            require_current=self._require_current,
            require_before_read=self._require_vault_entry,
        )
        try:
            return material.take_access_token()
        finally:
            material.close()

    def _receive_response(self, address, status, raw):
        # The host transport just admitted current authority after the complete
        # response read; this callback only advances the same local protocol.
        self._require_local()
        if (
            not self._provider_open
            or address is not self._address
            or self._raw is not None
            or not self._consumed
        ):
            self.close()
            raise TypedResourceOAuthUnavailable
        # Reject reflected credentials before handing bytes back to provider parsing.
        self._raw = self._bearer.admit_raw(raw)
        self._raw_digest = hashlib.sha256(raw).digest()

    def admit_protected_response(self, bounded_response_bytes):
        try:
            self._require_provider()
            if (
                self._admitted
                or self._raw is None
                or type(bounded_response_bytes) is not bytes
                or hashlib.sha256(bounded_response_bytes).digest() != self._raw_digest
            ):
                raise TypedResourceOAuthUnavailable
            self._admitted = True
            return self._raw
        except BaseException:
            self.close()
            raise TypedResourceOAuthUnavailable from None

    def admit_normalized(self, response):
        """Host-only, after the ordinary typed response has been validated."""
        try:
            self._require_provider()
            self._provider_open = False
            if not self._admitted:
                raise TypedResourceOAuthUnavailable
            self._require_normalized_current()
            return self._bearer.admit_normalized(
                canonical_json_bytes(response), raw_admission=self._raw
            )
        finally:
            self.close()

    def prepare_normalized(self, response):
        """Host-only comparison; the direct owner's fresh writer admits the result."""
        try:
            self._require_local()
            if not self._provider_open or not self._admitted or self._bearer is None:
                raise TypedResourceOAuthUnavailable
            self._provider_open = False
            return self._bearer.prepare_normalized(
                canonical_json_bytes(response), raw_admission=self._raw
            )
        except BaseException:
            self.close()
            raise TypedResourceOAuthUnavailable from None

    def _require_normalized_current(self):
        # The ordinary capability owner uses the same authority at entry and
        # settlement. Agent tool owners additionally enter their distinct
        # settlement authority after the provider's context has been closed.
        self._require_local()

    def close(self):
        self._open = self._provider_open = False
        if self._address is not None:
            self._address.close()
        if self._bearer is not None:
            self._bearer.close()
        self._raw = self._raw_digest = self._vault = None
