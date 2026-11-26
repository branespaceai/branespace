"""Ordinary typed OAuth invocation with one durable dispatch and guarded response."""

import hashlib
import time
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from threading import get_ident

from branespace.app.runtime.oauth.resource_http import OAuthPublicDnsResolver
from branespace.app.services.agents.tools.preparation.tools import _current_contributions
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.app.services.governance.authorizations.custody.resource import (
    ProtectedResourceOAuthContext,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_authorization_from_facts,
)
from branespace.app.services.governance.capabilities.admissions.observations import (
    PermissionAdmissionObservation,
)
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
from branespace.kernel.ports.external_authorizations.resources import OAuthResourceReadRequest
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_commands import (
    DirectResourceCompletionRequired,
)

from .oauth_admission import DirectOAuthAdmission
from .results import result_from_preparation, result_from_provider_return


class _DirectEntryDenied(Exception):
    def __init__(self, preparation):
        self.preparation = preparation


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

    def _require_local(self):
        super()._require_local()
        owner = self._owner
        owner._require_open()
        if (
            owner._busy
            or owner._writer_unknown
            or (self._acknowledged and owner.record.dispatch != self._dispatch)
        ):
            raise ValueError("oauth_direct_context_unavailable")

    def _require_current(self):
        self._require_local()
        self._owner.require_current()
        self._require_local()

    def _require_after_owned_transition(self):
        self._require_local()
        self._owner.require_acknowledged_current()

    def _require_address_preparation_current(self):
        self._require_local()

    def _require_transport_local(self):
        self._require_local()

    def _require_transport_token_entry(self):
        self._require_local()

    def _require_vault_entry(self):
        self._require_local()

    def _release_custodied_bearer(self):
        return self._bearer._release_oauth_access_token_from_host_continuation()

    def _mark_dispatch(self, record):
        owner = self._owner
        owner.record = owner.write(
            "mark_dispatch",
            expected=owner.record,
            base=owner.base,
            protected_resource_dispatch=record,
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
        self._writer_unknown = self._busy = False
        self._resource_reader = self._resource_owner = None
        self._last_acknowledgement = None
        self._direct_environment = None
        self.runtime = runtime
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
        self.history = publication.history
        if (publication.cursor.store_id, publication.cursor.history_id) != (
            self.history.identity.store_id,
            self.history.history_id,
        ):
            raise ValueError("oauth_direct_storage_history_changed")
        self.connection_type_id = facet.descriptor.payload["connection_type_id"]
        self._resource_owner = resources.enter_context(
            self.provider.oauth_resource_session(expected_history=self.history)
        )
        with self._resource_phase() as (selected, phase, facts, source_inputs):
            if facts.invocation is not None:
                raise ValueError("oauth_direct_invocation_already_used")
            if self._pre_handler_check is None:
                self._require_entry_permission(facts, phase)
            self.authorization = self._authorization_from_facts(
                facts, source_inputs, maintenance=True
            )
            if self._pre_handler_check is None:
                self._evaluate_resource_facts(
                    facts, source_inputs, selected=selected, phase=phase, maintenance=True
                )
                if not self._needs_refresh():
                    self._evaluate_resource_facts(
                        facts, source_inputs, selected=selected, phase=phase
                    )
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

    def _require_entry_permission(self, facts, phase):
        from .queries import revalidate_prepared_invocation

        values = dict(
            facts=facts,
            home=self.prepared.preparation.app_home,
            provider=self.provider,
            runtime=self.runtime,
            caller_plugin_id=self.envelope.caller_plugin_id,
            capability_name=self.envelope.capability_name,
        )
        boundary = (
            PermissionAdmissionObservation.for_resource_observation(**values)
            if phase is None
            else nullcontext(
                PermissionAdmissionObservation.from_current_facts(**values, phase=phase)
            )
        )
        with boundary as permission:
            denied = revalidate_prepared_invocation(
                prepared=self.prepared,
                request_envelope=self.envelope,
                _permission_observation=permission,
            )
            if denied is not None:
                raise _DirectEntryDenied(denied)

    def _authorization(self, *, maintenance=False):
        with self._resource_phase() as (_, _, facts, source_inputs):
            return self._authorization_from_facts(facts, source_inputs, maintenance=maintenance)

    def _authorization_from_facts(self, facts, source_inputs, *, maintenance=False):
        return resolve_oauth_typed_authorization_from_facts(
            home=self.prepared.preparation.app_home,
            plugin_source_roots=self.prepared.plugin_source_roots,
            mounted_runtime=self.mounted,
            provider_id=self.envelope.selected_provider_id,
            facts=facts,
            source_inputs=source_inputs,
            maintenance=maintenance,
        )

    @contextmanager
    def _resource_phase(self):
        self._require_open()
        if self._busy or self._writer_unknown:
            raise ValueError("oauth_direct_storage_phase_active")
        self._busy, self._last_acknowledgement = True, None
        try:
            with _borrow_observed_runtime_sources(
                home=self.prepared.preparation.app_home,
                plugin_source_roots=self.prepared.plugin_source_roots,
                mounted_runtime=self.mounted,
                runtime=self.runtime,
            ) as borrowed:
                facts = self._resource_owner.read_current(
                    OAuthResourceReadRequest(
                        connection_type_id=self.connection_type_id,
                        invocation_id=self.envelope.invocation_id,
                        caller_plugin_id=self.envelope.caller_plugin_id,
                        capability_name=self.envelope.capability_name,
                        plugin_ids=borrowed.plugin_ids,
                        runtime_cursor=borrowed.cursor,
                    )
                )
                borrowed.require_current()
                if not facts.current.disconnect_requested:
                    yield None, None, facts, borrowed.source_inputs
                    facts.require_issued()
                    borrowed.require_current()
                    self._require_open()
                    return
        finally:
            self._busy = False
        # Completion after disconnect needs the existing canonical dispatch/intent
        # ordering proof. Reacquire it in its original native phase; detached
        # facts above cannot authorize this state or relax its confirmation.
        with self._generic_resource_phase() as current:
            yield current

    @contextmanager
    def _generic_resource_phase(self):
        self._require_open()
        if self._busy or self._writer_unknown:
            raise ValueError("oauth_direct_storage_phase_active")
        self._busy = True
        facts = None
        try:
            with (
                _borrow_observed_runtime_sources(
                    home=self.prepared.preparation.app_home,
                    plugin_source_roots=self.prepared.plugin_source_roots,
                    mounted_runtime=self.mounted,
                    runtime=self.runtime,
                ) as borrowed,
                self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
            ):

                def acquire(storage, scope):
                    nonlocal facts
                    if scope is not None:
                        raise ValueError("oauth_direct_read_scope_changed")
                    if self._resource_reader is None:
                        self._resource_reader = storage.oauth_resource_reader()
                    observation, facts = self._resource_reader.acquire(
                        storage,
                        connection_type_id=self.connection_type_id,
                        invocation_id=self.envelope.invocation_id,
                        caller_plugin_id=self.envelope.caller_plugin_id,
                        capability_name=self.envelope.capability_name,
                        plugin_ids=borrowed.plugin_ids,
                        runtime_cursor=borrowed.cursor,
                    )
                    return observation, facts

                def confirm(cursor):
                    borrowed.require_current()
                    self._require_open()
                    observed = self._resource_reader.confirm(
                        self.provider,
                        facts,
                        plugin_ids=borrowed.plugin_ids,
                        cursor=cursor,
                    )
                    borrowed.require_current()
                    return observed

                with owner.observation_phase(acquire, confirm) as (storage, _, facts):
                    yield (
                        storage,
                        storage.transactions._storage_phase,
                        facts,
                        borrowed.source_inputs,
                    )
                    self._require_open()
            self._resource_reader.accept_selectors(facts)
        finally:
            self._busy = False

    def _require_open(self):
        if not self._open or get_ident() != self._thread:
            raise ValueError("oauth_direct_invocation_unavailable")

    @staticmethod
    def _participants(storage):
        return storage.transactions, storage.direct_resource_invocations, storage.history

    def _require_participants(self, storage, participants):
        self._require_open()
        if self._writer_unknown or any(
            actual is not expected
            for actual, expected in zip(self._participants(storage), participants, strict=True)
        ):
            raise ValueError("oauth_direct_storage_participants_changed")
        storage.require_coherent_read()

    def _require_storage(self, storage, participants, *, observation=None):
        self._require_participants(storage, participants)
        if observation is None:
            storage.history.require_current(self.history)
        elif observation.history != self.history:
            raise ValueError("oauth_direct_storage_history_changed")

    @contextmanager
    def _read(self):
        self._require_open()
        if self._busy:
            raise ValueError("oauth_direct_storage_phase_active")
        self._busy = True
        try:
            with (
                self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
                owner.admitted_read() as (storage, _),
            ):
                participants = self._participants(storage)
                self._require_storage(storage, participants)
                yield storage, participants
                self._require_storage(storage, participants)
        finally:
            self._busy = False

    def write(self, operation, *, require_authority=True, normalized=None, **values):
        self._require_open()
        if self._writer_unknown or operation not in ("reserve", "mark_dispatch", "settle"):
            raise ValueError("oauth_direct_writer_unavailable")
        if self._busy:
            raise ValueError("oauth_direct_storage_phase_active")
        self._busy = True
        try:
            fixed = require_authority and self._direct_environment is not None
            if fixed:
                from .oauth_commands import execute_direct_command

                try:
                    expected = execute_direct_command(
                        self, operation, normalized=normalized, values=values
                    )
                except DirectResourceCompletionRequired:
                    # The fixed writer observed a disconnect and rolled back
                    # before mutation. The generic path must acquire its own
                    # complete current intent, exact receipt and native fence.
                    self._direct_environment = None
                    fixed = False
            if not fixed:
                with (
                    self.provider.phase_session(
                        readonly=False, expected_history=self.history
                    ) as owner,
                    owner.admitted_transaction() as (storage, _, _),
                ):
                    participants = self._participants(storage)

                    with ExitStack() as facts_owner:
                        observed = (
                            facts_owner.enter_context(
                                self._writer_resource_facts(storage, participants)
                            )
                            if require_authority
                            else None
                        )

                        def require_current():
                            if require_authority:
                                self.require_current(
                                    storage=storage,
                                    participants=participants,
                                    _writer_observation=observed,
                                )
                            else:
                                self._require_storage(storage, participants)

                        values[
                            "require_evidence" if operation == "settle" else "require_current"
                        ] = require_current
                        journal = storage.direct_resource_invocations
                        if normalized is not None:
                            if operation != "settle":
                                raise ValueError("oauth_direct_normalized_settlement_unavailable")
                            require_current()
                            current = (
                                observed[0].invocation
                                if observed is not None
                                else journal.get(self.envelope.invocation_id)
                            )
                            if current != values["expected"]:
                                raise ValueError("oauth_direct_normalized_receipt_changed")
                            digest = self._consume_normalized(normalized, current)
                            settlement = values["settlement"]
                            if (digest is None) != (
                                settlement["state"] == "outcome_unknown"
                                and settlement["diagnostic_code"] == "credential_reflection_blocked"
                            ):
                                raise ValueError("oauth_direct_normalized_outcome_changed")
                            values["settlement"] = settlement | {
                                "response_admission_digest": digest
                            }
                        command = {
                            "reserve": journal.reserve,
                            "mark_dispatch": journal.mark_dispatch,
                            "settle": journal.settle,
                        }[operation]
                        observed_command = getattr(journal, "_with_observed_transition", None)
                        if observed_command is None and operation != "settle":
                            observed_command = getattr(journal, "_with_observed_fence", None)
                        if require_authority and observed_command is not None:
                            facts, _, checkpoint = observed
                            command = observed_command(
                                operation,
                                facts,
                                storage.transactions._storage_phase,
                                checkpoint,
                            )
                        expected = command(**values)
                    self._require_storage(storage, participants)
        except TransactionOutcomeUnknownError:
            # Retire the failed writer before sanitized provider errors escape.
            self._writer_unknown = True
            raise
        finally:
            self._busy = False
        # The journal joined our writer. Its inner readback is uncommitted;
        # acknowledge the transition only after independent committed readback.
        self._resource_owner.discard_retained_facts()
        if require_authority:
            return self._acknowledge(expected)
        current = self.inspect()
        if current != expected:
            self._writer_unknown = True
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return current

    def _acknowledge(self, expected):
        self._before_resource_observation()
        with self._resource_phase() as (selected, phase, facts, source_inputs):
            current = facts.invocation
            if current != expected:
                self._writer_unknown = True
                raise ValueError("oauth_direct_acknowledgement_unknown")
            # Receipt truth precedes policy. Revocation after commit withholds
            # the next effect but cannot turn the acknowledged write into abort.
            self.record = current
            self._evaluate_resource_facts(
                facts,
                source_inputs,
                selected=selected,
                phase=phase,
                allow_settled=current.settlement is not None,
            )
        self._last_acknowledgement = (current, facts if phase is None else None)
        return current

    def require_acknowledged_current(self):
        self._require_open()
        acknowledgement, self._last_acknowledgement = self._last_acknowledgement, None
        if (
            acknowledgement is None
            or acknowledgement[0] is not self.record
            or self._writer_unknown
            or time.monotonic_ns() >= self.deadline_ns
        ):
            raise ValueError("oauth_direct_acknowledgement_unavailable")
        self.scope._run_while_active(lambda: None)
        if acknowledgement[1] is not None:
            acknowledgement[1].require_issued()

    def _before_resource_observation(self):
        self._require_open()
        if self._busy or time.monotonic_ns() >= self.deadline_ns:
            raise ValueError("oauth_direct_authority_unavailable")
        self._busy = True
        try:
            if self._pre_handler_check is not None and self._pre_handler_check() is not None:
                raise ValueError("oauth_direct_authority_unavailable")
        finally:
            self._busy = False
        self._require_open()
        if time.monotonic_ns() >= self.deadline_ns:
            raise ValueError("oauth_direct_invocation_unavailable")

    def inspect(self):
        with self._read() as (storage, _):
            return storage.direct_resource_invocations.get(self.envelope.invocation_id)

    def require_current(
        self, *, maintenance=False, storage=None, participants=None, _writer_observation=None
    ):
        from .queries import revalidate_prepared_invocation

        if not self._open or get_ident() != self._thread or time.monotonic_ns() >= self.deadline_ns:
            raise ValueError("oauth_direct_invocation_unavailable")
        self.scope._run_while_active(lambda: None)
        if storage is None:
            self._before_resource_observation()
            with self._resource_phase() as (selected, phase, facts, source_inputs):
                self._evaluate_resource_facts(
                    facts, source_inputs, selected=selected, phase=phase, maintenance=maintenance
                )
            return
        if _writer_observation is None:
            raise ValueError("oauth_direct_observation_unavailable")
        facts, borrowed, checkpoint = _writer_observation
        self._require_participants(storage, participants)
        transactions, scope = storage.transactions, storage.transactions._scope
        observation = facts.storage_observation
        with PermissionAdmissionObservation.for_writer_facts(
            facts=facts,
            session=storage,
            scope=scope,
            checkpoint=checkpoint,
            home=self.prepared.preparation.app_home,
            provider=self.provider,
            runtime=self.runtime,
            caller_plugin_id=self.envelope.caller_plugin_id,
            capability_name=self.envelope.capability_name,
        ) as permission:
            if (
                revalidate_prepared_invocation(
                    prepared=self.prepared,
                    request_envelope=self.envelope,
                    _permission_observation=permission,
                )
                is not None
            ):
                raise ValueError("oauth_direct_grant_unavailable")
            if self._pre_handler_check is not None and self._pre_handler_check() is not None:
                raise ValueError("oauth_direct_authority_unavailable")
            transactions.require_phase_unchanged(scope, checkpoint)
            borrowed.require_current()
            self._require_storage(storage, participants, observation=observation)
            current = self._authorization_from_facts(
                facts, borrowed.source_inputs, maintenance=maintenance
            )
            self._require_authorization(current)
            if self.record is not None:
                if facts.invocation != self.record or facts.invocation.settlement is not None:
                    raise ValueError("oauth_direct_invocation_stale")
                if facts.current.disconnect_requested:
                    storage.direct_resource_invocations.require_oauth_fence(self.record.reservation)
                else:
                    facts.require_oauth_fence(self.record.reservation)
            borrowed.require_current()

    def _evaluate_resource_facts(
        self,
        facts,
        source_inputs,
        *,
        selected=None,
        phase=None,
        maintenance=False,
        allow_settled=False,
    ):
        from .queries import revalidate_prepared_invocation

        values = dict(
            facts=facts,
            home=self.prepared.preparation.app_home,
            provider=self.provider,
            runtime=self.runtime,
            caller_plugin_id=self.envelope.caller_plugin_id,
            capability_name=self.envelope.capability_name,
        )
        boundary = (
            PermissionAdmissionObservation.for_resource_observation(**values)
            if phase is None
            else nullcontext(
                PermissionAdmissionObservation.from_current_facts(**values, phase=phase)
            )
        )
        with boundary as permission:
            if (
                revalidate_prepared_invocation(
                    prepared=self.prepared,
                    request_envelope=self.envelope,
                    _permission_observation=permission,
                )
                is not None
            ):
                raise ValueError("oauth_direct_grant_unavailable")
            current = self._authorization_from_facts(facts, source_inputs, maintenance=maintenance)
            self._require_authorization(current)
            if self.record is not None:
                if facts.invocation != self.record or (
                    facts.invocation.settlement is not None and not allow_settled
                ):
                    raise ValueError("oauth_direct_invocation_stale")
                if facts.current.disconnect_requested:
                    if selected is None:
                        raise ValueError("oauth_direct_disconnect_evidence_unavailable")
                    selected.direct_resource_invocations.require_oauth_fence(
                        self.record.reservation
                    )
                else:
                    facts.require_oauth_fence(self.record.reservation)

        if facts.current.disconnect_requested:
            self._direct_environment = None
        if not maintenance and self.record is None and self._pre_handler_check is None:
            from .oauth_environment import prepare_direct_environment

            self._direct_environment = prepare_direct_environment(
                owner=self,
                facts=facts,
                source_inputs=source_inputs,
            )

    @contextmanager
    def _writer_resource_facts(self, storage, participants):
        # Acquire once on the admitted writer, before its read-only prefix check.
        # Policy and the journal consume these facts against this original witness.
        self._require_participants(storage, participants)
        transactions = storage.transactions
        scope = transactions._scope
        checkpoint = transactions.phase_checkpoint(scope)
        reader = storage.oauth_resource_reader()
        try:
            with _borrow_observed_runtime_sources(
                home=self.prepared.preparation.app_home,
                plugin_source_roots=self.prepared.plugin_source_roots,
                mounted_runtime=self.mounted,
                runtime=self.runtime,
            ) as borrowed:
                observation, facts = reader.acquire(
                    storage,
                    connection_type_id=self.connection_type_id,
                    invocation_id=self.envelope.invocation_id,
                    caller_plugin_id=self.envelope.caller_plugin_id,
                    capability_name=self.envelope.capability_name,
                    plugin_ids=borrowed.plugin_ids,
                    runtime_cursor=borrowed.cursor,
                )
                self._require_storage(storage, participants, observation=observation)
                yield facts, borrowed, checkpoint
                borrowed.require_current()

        finally:
            # No selector/raw-fact retention is published from an uncommitted writer.
            reader.close()

    def _require_authorization(self, current):
        if (
            current.typed_binding_commitments != self.authorization.typed_binding_commitments
            or current.origin.consumer_binding != self.authorization.origin.consumer_binding
            or current.metadata != self.authorization.metadata
        ):
            raise ValueError("oauth_direct_authorization_stale")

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
        if self._direct_environment is None:
            with self._resource_phase() as (_, _, facts, _):
                value["oauth_fences"] = facts.prepare_oauth_fences(value)
        self.record = self.write(
            "reserve",
            base=self.base,
            reservation=value,
        )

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
        if self._pre_handler_check is not None:
            self.require_current(maintenance=True)
        else:
            self._before_resource_observation()
            self.scope._run_while_active(lambda: None)
        before = self.authorization
        if self._needs_refresh():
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
            self._resource_owner.discard_retained_facts()
            if self._pre_handler_check is not None:
                self._adopt_refreshed_authorization(before, self._authorization())
            else:
                self._before_resource_observation()
                with self._resource_phase() as (selected, phase, facts, source_inputs):
                    self._adopt_refreshed_authorization(
                        before, self._authorization_from_facts(facts, source_inputs)
                    )
                    self._evaluate_resource_facts(
                        facts, source_inputs, selected=selected, phase=phase
                    )
        if self._pre_handler_check is not None:
            self.require_current()

    def _needs_refresh(self):
        current = self.authorization
        return current.snapshot.lifecycle.state == "refreshing" or (
            current.metadata.payload["refresh_available"]
            and current.metadata.payload["expires_at_epoch_ms"] <= self.deadline_epoch_ms + 60_000
        )

    def _adopt_refreshed_authorization(self, before, after):
        if (
            after.typed_binding_commitments != before.typed_binding_commitments
            or after.origin.consumer_binding != before.origin.consumer_binding
        ):
            raise ValueError("oauth_direct_authorization_changed")
        self.authorization = after

    def _consume_normalized(self, ticket, current):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.response_custody import (
            typed_response_binding,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            value_digest,
        )

        if current is None or current.dispatch is None or current.settlement is not None:
            raise ValueError("oauth_direct_normalized_receipt_unavailable")
        reservation = current.reservation.payload
        if (
            reservation["invocation_id"] != self.envelope.invocation_id
            or reservation["authority_scope"] != self.authorization.typed_binding_commitments
            or reservation["consumer_binding"] != self.authorization.origin.consumer_binding
        ):
            raise ValueError("oauth_direct_normalized_binding_changed")
        return ticket.consume(
            expected_binding=typed_response_binding(
                operation_id=self.envelope.invocation_id,
                source_binding_digest=self.authorization.origin.consumer_digest,
                recipient_acceptance_digest=reservation["authority_scope"][
                    "recipient_confidentiality_acceptance_digest"
                ],
                dispatch_fence_digest=current.dispatch["dispatch_fence_digest"],
                protected_resource_dispatch_digest=value_digest(
                    "connection.authorization.oauth.protected_resource_dispatch.v1",
                    current.dispatch["protected_resource_dispatch"],
                ),
                **reservation["oauth_fences"],
            )
        )

    def settle(self, *, state, diagnostic=None, admission=None, normalized=None):
        # Success is based on the exact independently acknowledged marker; its
        # writer acquires a fresh canonical receipt and authority before append.
        # Failure recovery must instead inspect the actual marker after an
        # uncertain acknowledgement, so it cannot mistake dispatch for absence.
        current = self.record if state == "succeeded" else self.inspect()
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
            self._require_open()
            if time.monotonic_ns() >= self.deadline_ns:
                raise ValueError("oauth_direct_invocation_unavailable")
            self.scope._run_while_active(lambda: None)
            # Do not adopt an unexpected marker as the new acknowledgement.
            # The writer below acquires and validates fresh authority itself.
            if current != self.record:
                raise ValueError("oauth_direct_invocation_stale")
        if current.dispatch is not None and state != "succeeded":
            state = "outcome_unknown"
        self.record = current
        self.record = self.write(
            "settle",
            expected=current,
            base=self.base,
            settlement={
                "state": state,
                "diagnostic_code": diagnostic,
                "response_admission_digest": admission,
            },
            require_authority=state == "succeeded",
            normalized=normalized,
        )
        return self.record

    def close(self):
        self._open = False
        if self._resource_reader is not None:
            self._resource_reader.close()
        if self._resource_owner is not None:
            self._resource_owner.close()


def invoke_oauth_provider_if_selected(
    *,
    prepared,
    runtime,
    handler,
    pre_handler_check=None,
    _entry_revalidation_deferred=False,
):
    """Return None only for a provider with no registered OAuth context variant."""
    if type(_entry_revalidation_deferred) is not bool:
        raise ValueError("oauth_direct_entry_mode_invalid")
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
        admission = prepared._oauth_admission
        if type(admission) is not DirectOAuthAdmission:
            raise ValueError("oauth_direct_admission_unavailable")
        admission.require_available(prepared.request_envelope, runtime)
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
            try:
                if prepared._oauth_admission is not admission:
                    raise ValueError("oauth_direct_admission_changed")
                admission.consume(prepared.request_envelope, runtime)
            except ValueError:
                # A losing pre-entry reader owns no durable command. It must
                # not inspect or settle another invocation's winning record.
                return failed("unavailable")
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
            normalized = context.prepare_normalized(value)
            if normalized.reflection_blocked:
                owner.settle(
                    state="outcome_unknown",
                    diagnostic="credential_reflection_blocked",
                    normalized=normalized,
                )
                return failed("outcome_unknown")
            result = result_from_provider_return(
                preparation=prepared.preparation,
                request_envelope=owner.envelope,
                provider_return=value,
            )
            if result.invocation_state != "succeeded":
                raise ValueError("oauth_direct_response_invalid")
            owner.settle(state="succeeded", normalized=normalized)
            return replace(
                result,
                _storage_provider=owner.provider,
                _storage_history=owner.history,
                _direct_resource_invocation=True,
            )
        except _DirectEntryDenied as exc:
            return result_from_preparation(preparation=exc.preparation)
        except BaseException as exc:
            if _entry_revalidation_deferred and owner is None and isinstance(exc, Exception):
                from .queries import revalidate_prepared_invocation

                if prepared._oauth_admission is not admission:
                    return failed("unavailable")
                try:
                    admission.require_available(prepared.request_envelope, runtime)
                except ValueError:
                    return failed("unavailable")
                denied = revalidate_prepared_invocation(
                    prepared=prepared,
                    request_envelope=prepared.request_envelope,
                )
                if denied is not None:
                    return result_from_preparation(preparation=denied)
                # Classification cannot turn a failed OAuth acquisition into
                # another attempt or authorize any maintenance/recovery work.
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
