"""Ordinary typed OAuth invocation with one durable dispatch and guarded response."""

import hashlib
import time
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from threading import get_ident

from branespace.app.runtime.oauth.resource_http import OAuthPublicDnsResolver
from branespace.app.services.agents.tools.preparation.tools import _current_contributions
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.governance.authorizations.custody.resource import (
    ProtectedResourceOAuthContext,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_authorization,
)
from branespace.app.services.governance.connections import resolve_global_default_connection
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.declarations.projections import _validate_instance
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .oauth_admission import DirectOAuthAdmission
from .results import result_from_provider_return


class _DirectOAuthContext(ProtectedResourceOAuthContext):
    def __init__(self, owner):
        self._owner = owner
        self._initialize(
            authorization=owner.authorization,
            runtime_scope=owner.scope,
            resolver=OAuthPublicDnsResolver(),
            vault=owner.prepared.vault,
            commitments=owner.authorization.typed_binding_commitments,
            operation_id=owner.envelope.invocation_id,
            deadline_ns=owner.deadline_ns,
            fences=owner.record.reservation.payload["oauth_fences"],
        )

    def _require_current(self):
        if not self._open or get_ident() != self._thread:
            raise ValueError("oauth_direct_context_unavailable")
        self._owner.require_current()
        if self._acknowledged and self._owner.record.dispatch != self._dispatch:
            raise ValueError("oauth_direct_context_unavailable")

    def _mark_dispatch(self, record):
        owner = self._owner
        owner.record = owner.write(
            owner.store.mark_dispatch,
            expected=owner.record,
            base=owner.base,
            protected_resource_dispatch=record,
            require_current=lambda: owner.require_current(coherent=True),
        )
        return owner.record.dispatch

    def _invalidate_recipient(self):
        if self._bearer is None or not self._bearer.reflection_blocked:
            raise ValueError("oauth_direct_rejection_unavailable")
        self._owner.settle(state="outcome_unknown", diagnostic="credential_reflection_blocked")


class _DirectInvocation:
    def __init__(self, prepared, runtime, facet, handler, resources, pre_handler_check):
        self.prepared, self.envelope, self.handler = prepared, prepared.request_envelope, handler
        self._thread, self._open, self.record = get_ident(), True, None
        self._writer_unknown = False
        self._pre_handler_check = pre_handler_check
        self.deadline_ns = time.monotonic_ns() + 60_000_000_000
        self.deadline_epoch_ms = time.time_ns() // 1_000_000 + 60_000
        self.mounted = mount_plugin_runtime(
            home=prepared.preparation.app_home,
            loading_result=runtime,
            source_roots=prepared.plugin_source_roots,
        )
        self.scope = resources.enter_context(self.mounted.open_operation_scope())
        publication = runtime._publication_metadata
        self.provider = prepared._storage_provider
        if (
            self.provider is None
            or publication is None
            or publication.home != prepared.preparation.app_home
            or type(publication.history) is not CoreHistoryAdmission
        ):
            raise ValueError("oauth_direct_storage_unavailable")
        self.storage = resources.enter_context(self.provider.session())
        self.transactions = self.storage.transactions
        self.store = self.storage.direct_resource_invocations
        self._history_reader = self.storage.history
        self.history = publication.history
        with self.storage.read_snapshot():
            if (publication.cursor.store_id, publication.cursor.history_id) != (
                self.history.identity.store_id,
                self.history.history_id,
            ):
                raise ValueError("oauth_direct_storage_history_changed")
            self._require_storage()
            if self.store.get(self.envelope.invocation_id) is not None:
                raise ValueError("oauth_direct_invocation_already_used")
        self.connection_type_id = facet.descriptor.payload["connection_type_id"]
        self.authorization = self._authorization(maintenance=True)
        parent = self.authorization.origin.consumer_binding
        if (parent["provider_id"], parent["provider_plugin_id"], parent["capability_name"]) != (
            self.envelope.selected_provider_id,
            self.envelope.selected_provider_plugin_id,
            self.envelope.selected_capability_name,
        ) or not handler.accepts_context:
            raise ValueError("oauth_direct_provider_unavailable")
        families = [
            family
            for contribution in _current_contributions(runtime)
            if contribution.plugin_id == parent["contract_steward_plugin_id"]
            for family in contribution.contract_families
            if family.policy.digest == parent["typed_contract_policy_digest"]
        ]
        if len(families) != 1:
            raise ValueError("oauth_direct_contract_unavailable")
        self.family = families[0]
        _validate_instance(
            self.family.request_projection.package.request_schema, self.envelope.payload
        )
        self.base = capability_invocation_trace_payload(
            **{
                key: getattr(self.envelope, key)
                for key in (
                    "invocation_id",
                    "command_name",
                    "command_origin",
                    "caller_plugin_id",
                    "capability_name",
                    "requested_provider_id",
                    "selected_provider_id",
                    "selected_provider_plugin_id",
                    "selected_capability_name",
                    "selected_risk_class",
                )
            },
            invocation_state="unavailable",
            invocation_reason="Protected-resource invocation unavailable.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    def _authorization(self, *, maintenance=False):
        default = resolve_global_default_connection(
            home=self.prepared.preparation.app_home,
            plugin_source_roots=self.prepared.plugin_source_roots,
            connection_type_id=self.connection_type_id,
            storage_provider=self.provider,
        )
        if not default.available:
            raise ValueError("oauth_direct_default_unavailable")
        return resolve_oauth_typed_authorization(
            home=self.prepared.preparation.app_home,
            plugin_source_roots=self.prepared.plugin_source_roots,
            mounted_runtime=self.mounted,
            provider_id=self.envelope.selected_provider_id,
            connection_id=default.default_connection_id,
            maintenance=maintenance,
            storage_provider=self.provider,
        )

    def _require_storage(self):
        if (
            self._writer_unknown
            or self.storage.transactions is not self.transactions
            or self.storage.direct_resource_invocations is not self.store
            or self.storage.history is not self._history_reader
        ):
            raise ValueError("oauth_direct_storage_participants_changed")
        self.storage.require_coherent_read()
        self.storage.history.require_current(self.history)

    def write(self, operation, **values):
        if self._writer_unknown:
            raise ValueError("oauth_direct_writer_unavailable")
        try:
            return operation(**values)
        except TransactionOutcomeUnknownError:
            # Provider-facing contexts sanitize exceptions. Retain uncertainty
            # at its owner before that sanitization can erase the writer state.
            self._writer_unknown = True
            raise

    def inspect(self):
        with self.storage.read_snapshot():
            self._require_storage()
            return self.store.get(self.envelope.invocation_id)

    def require_current(self, *, maintenance=False, coherent=False):
        from .queries import revalidate_prepared_invocation

        if not self._open or get_ident() != self._thread or time.monotonic_ns() >= self.deadline_ns:
            raise ValueError("oauth_direct_invocation_unavailable")
        self.scope._run_while_active(lambda: None)
        if (
            revalidate_prepared_invocation(prepared=self.prepared, request_envelope=self.envelope)
            is not None
        ):
            raise ValueError("oauth_direct_grant_unavailable")
        if self._pre_handler_check is not None and self._pre_handler_check() is not None:
            raise ValueError("oauth_direct_authority_unavailable")
        current = self._authorization(maintenance=maintenance)
        if (
            current.typed_binding_commitments != self.authorization.typed_binding_commitments
            or current.origin.consumer_binding != self.authorization.origin.consumer_binding
            or current.metadata != self.authorization.metadata
        ):
            raise ValueError("oauth_direct_authorization_stale")
        with nullcontext() if coherent else self.storage.read_snapshot():
            self._require_storage()
            if self.record is not None:
                observed = self.store.get(self.envelope.invocation_id)
                if observed != self.record or observed.settlement is not None:
                    raise ValueError("oauth_direct_invocation_stale")
                self.store.require_oauth_fence(self.record.reservation)

    def reserve(self):
        self._refresh_before_reservation()
        value = {
            "invocation_id": self.envelope.invocation_id,
            "deadline_epoch_ms": self.deadline_epoch_ms,
            "consumer_binding": self.authorization.origin.consumer_binding,
            "authority_scope": self.authorization.typed_binding_commitments,
            "request_digest": "sha256:"
            + hashlib.sha256(canonical_json_bytes(self.envelope.payload)).hexdigest(),
        }
        with self.storage.read_snapshot():
            self._require_storage()
            value["oauth_fences"] = self.store.prepare_oauth_fences(value)
        self.record = self.write(
            self.store.reserve,
            base=self.base,
            reservation=value,
            require_current=lambda: self.require_current(coherent=True),
        )
        if self.inspect() != self.record:
            raise ValueError("oauth_direct_acknowledgement_unknown")

    def _refresh_before_reservation(self):
        from branespace.app.services.governance.authorizations.lifecycle.refresh import (
            refresh_oauth_authorization,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
            POINTER_SCHEMA_ID,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            value_digest,
        )

        # No token mutation precedes this call's ordinary grant, exact package,
        # source, connection and recipient checks. Refresh preserves its deadline.
        self.require_current(maintenance=True)
        before = self.authorization
        if before.snapshot.lifecycle.state == "refreshing" or (
            before.metadata.payload["refresh_available"]
            and before.metadata.payload["expires_at_epoch_ms"] <= self.deadline_epoch_ms + 60_000
        ):
            refresh_oauth_authorization(
                home=self.prepared.preparation.app_home,
                plugin_source_roots=self.prepared.plugin_source_roots,
                mounted_runtime=self.mounted,
                connection_id=before.origin.connection_id,
                expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, before.snapshot.pointer),
                operation_deadline_epoch_ms=self.deadline_epoch_ms,
                vault=self.prepared.vault,
                storage_provider=self.provider,
            )
            after = self._authorization()
            if (
                after.typed_binding_commitments != before.typed_binding_commitments
                or after.origin.consumer_binding != before.origin.consumer_binding
            ):
                raise ValueError("oauth_direct_authorization_changed")
            self.authorization = after
        self.require_current()

    def settle(self, *, state, diagnostic=None, admission=None):
        # Read the actual marker after any uncertain acknowledgement. A caller's
        # old in-memory stage never proves that dispatch did not happen.
        current = self.inspect()
        if current is None:
            raise ValueError("oauth_direct_invocation_unavailable")
        if current.settlement is not None:
            if current.settlement != {
                "state": state,
                "diagnostic_code": diagnostic,
                "response_admission_digest": admission,
            }:
                raise ValueError("oauth_direct_settlement_changed")
            return current
        if state == "succeeded":
            self.require_current()
        if current.dispatch is not None and state != "succeeded":
            state = "outcome_unknown"
        self.record = current
        self.record = self.write(
            self.store.settle,
            expected=current,
            base=self.base,
            settlement={
                "state": state,
                "diagnostic_code": diagnostic,
                "response_admission_digest": admission,
            },
            require_evidence=(
                lambda: (
                    self.require_current(coherent=True)
                    if state == "succeeded"
                    else self._require_storage()
                )
            ),
        )
        if self.inspect() != self.record:
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return self.record

    def close(self):
        self._open = False


def invoke_oauth_provider_if_selected(*, prepared, runtime, handler, pre_handler_check=None):
    """Return None only for a provider with no registered OAuth context variant."""
    matches = [
        facet
        for facet in runtime.authorization_resources
        if facet.descriptor.payload["provider_id"] == prepared.request_envelope.selected_provider_id
    ]
    if not matches:
        return None
    from .results import _provider_failure_result

    def failed(state):
        result = _provider_failure_result(
            preparation=prepared.preparation,
            request_envelope=prepared.request_envelope,
            invocation_state=state,
            provider_failure_code="provider_failed",
        )
        return replace(
            result,
            _storage_provider=prepared._storage_provider,
            _storage_history=None if owner is None else owner.history,
            _direct_resource_invocation=True,
            invocation_reason="Protected-resource invocation unavailable.",
            provider_error_type=None if state == "unavailable" else result.provider_error_type,
            provider_error_reason=None if state == "unavailable" else result.provider_error_reason,
        )

    owner = None
    try:
        if type(prepared._oauth_admission) is not DirectOAuthAdmission:
            raise ValueError("oauth_direct_admission_unavailable")
        prepared._oauth_admission.consume(prepared.request_envelope, runtime)
    except Exception:
        return failed("unavailable")
    with ExitStack() as resources:
        try:
            if len(matches) != 1:
                raise ValueError("oauth_direct_provider_unavailable")
            owner = _DirectInvocation(
                prepared, runtime, matches[0], handler, resources, pre_handler_check
            )
            resources.callback(owner.close)
            owner.reserve()
            context = _DirectOAuthContext(owner)
            resources.callback(context.close)
            raw = handler.handler(owner.envelope, context)
            if type(raw) is CapabilityInvocationResponseEnvelope:
                if (
                    raw.invocation_id,
                    raw.provider_id,
                    raw.provider_plugin_id,
                    raw.capability_name,
                ) != (
                    owner.envelope.invocation_id,
                    owner.envelope.selected_provider_id,
                    owner.envelope.selected_provider_plugin_id,
                    owner.envelope.selected_capability_name,
                ):
                    raise ValueError("oauth_direct_response_mismatch")
                raw = raw.data
            value = bounded_json_value(raw)
            _validate_instance(owner.family.response_projection.package.response_schema, value)
            admission = context.admit_normalized(value)
            result = result_from_provider_return(
                preparation=prepared.preparation,
                request_envelope=owner.envelope,
                provider_return=value,
            )
            if result.invocation_state != "succeeded":
                raise ValueError("oauth_direct_response_invalid")
            owner.settle(state="succeeded", admission=admission)
            return replace(
                result,
                _storage_provider=owner.provider,
                _storage_history=owner.history,
                _direct_resource_invocation=True,
            )
        except BaseException as exc:
            state = "provider_failed"
            if isinstance(exc, TransactionOutcomeUnknownError) or (
                owner is not None and owner._writer_unknown
            ):
                # Exclude the original writer before any recovery write. A new
                # connection or an absent read is not proof of its outcome.
                state = "outcome_unknown"
            elif owner is not None:
                try:
                    current = owner.inspect()
                    if current is not None:
                        settled = (
                            current if current.settlement is not None else owner.settle(state=state)
                        )
                        state = settled.settlement["state"]
                        if state == "succeeded":
                            state = "unavailable"
                except Exception:
                    state = "outcome_unknown"
            if not isinstance(exc, Exception):
                raise
            return failed(state)
