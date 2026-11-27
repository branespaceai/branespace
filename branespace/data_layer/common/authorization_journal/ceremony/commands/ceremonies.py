"""Canonical OAuth ceremonies with one leased writer and explicit host participants."""

from __future__ import annotations

import time
from contextlib import contextmanager

from branespace.data_layer.common.authorization_journal.ceremony.commands import (
    ceremony_credentials,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
    current_projection,
    require_expected_current,
    source_command,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    interrupt_metadata_effects,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _CONSUMED_STAGES,
    _LIFECYCLE,
    _LIFECYCLE_FIELDS,
    _REVIEW_STAGES,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_RESERVED,
    reserve_pending_event,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
    validate_connection_id,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
    OAuthPendingAttempt,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BINDING_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.approvals import (
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    _operation_approval,
    approval_event,
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    effect_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    OAuthCallbackAdmission,
    OAuthOperationSnapshot,
    operation_reserved_event,
    operation_settled_event,
    operation_staged_event,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    identity,
    record,
    value_digest,
)


class AuthorizationCeremonyJournal:
    def metadata_effects(self, *, require_effect_current, require_result):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
            AuthorizationMetadataEffectStore,
        )

        return AuthorizationMetadataEffectStore(
            self,
            require_effect_current=require_effect_current,
            require_result=require_result,
        )

    def observe_custody(
        self, *, scope, expected, successor, operation_id, evidence_digest, require_evidence
    ):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
            observe_custody,
        )

        return observe_custody(
            self,
            scope=scope,
            expected=expected,
            successor=successor,
            operation_id=operation_id,
            evidence_digest=evidence_digest,
            require_evidence=require_evidence,
        )

    def request_disconnect(
        self, *, scope, expected, operation_id, requested_at_epoch_ms, require_operator
    ):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
            request_disconnect,
        )

        return request_disconnect(
            self,
            scope=scope,
            expected=expected,
            operation_id=operation_id,
            requested_at_epoch_ms=requested_at_epoch_ms,
            require_operator=require_operator,
        )

    def reserve_disconnect(self, *, scope, expected, operation, require_owner):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
            reserve_disconnect,
        )

        return reserve_disconnect(
            self, scope=scope, expected=expected, operation=operation, require_owner=require_owner
        )

    def settle_disconnect(self, *, scope, expected, require_owner):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
            settle_disconnect,
        )

        return settle_disconnect(self, scope=scope, expected=expected, require_owner=require_owner)

    def cancel_refresh(self, *, scope, expected_operation):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
            cancel_refresh,
        )

        return cancel_refresh(self, scope=scope, expected_operation=expected_operation)

    def reserve_refresh(self, *, scope, expected, operation, invocation, require_current):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
            reserve_refresh,
        )

        return reserve_refresh(
            self,
            scope=scope,
            expected=expected,
            operation=operation,
            invocation=invocation,
            require_current=require_current,
        )

    def require_refresh_grant(self, *, authority, revision=None, before_sequence=None):
        return self._require_refresh_grant(
            authority=authority, revision=revision, before_sequence=before_sequence
        )

    def require_connection_custody_removed(self, *, scope, connection_id):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAUTH_AUTHORIZATION_PROFILE_ID,
        )

        with self._mutation(scope):
            current = self.get_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
            if current is not None and (
                current.lifecycle.state != "disconnected"
                or current.disconnect_requested
                or current.lease.operation_id is not None
                or current.binding is not None
                or current.pointer is not None
                or any(c.state.status != "proven_deleted" for c in current.custody)
            ):
                raise AuthorizationCeremonyConflict

    def get_authorization(self, authorization_id):
        """Inspect complete canonical history; ordinary workflows use get_current."""
        identity(authorization_id)
        current_projection(self).require_audit_boundary()
        with self._snapshot():
            return self._read_snapshot(authorization_id)

    def get_current(self, authorization_id):
        identity(authorization_id)
        return current_projection(self).current(authorization_id=authorization_id)

    def get_current_source_inputs(self, **selectors):
        return current_projection(self).source_inputs(**selectors)

    def get_catalog_source_inputs(
        self, *, authorization_profile_id, expected_authorization_id, **selectors
    ):
        identity(expected_authorization_id)
        return current_projection(self).source_inputs(
            **selectors,
            catalog_coordinate=(authorization_profile_id, expected_authorization_id),
        )

    def observe_source_facts(self, facts):
        return current_projection(self).observed_source_facts(facts)

    def get_current_operation(self, operation_id):
        identity(operation_id)
        return current_projection(self).current(operation_id=operation_id)

    def get_current_for_connection(self, connection_id, authorization_profile_id):
        validate_connection_id(connection_id)
        phase = getattr(getattr(self, "_transactions", None), "_storage_phase", None)
        resource_source = getattr(phase, "_catalog_activation_selectors", None) is not None
        return current_projection(self).current(
            connection_id=connection_id,
            profile_id=authorization_profile_id,
            **({"resource_source": True} if resource_source else {}),
        )

    _require_expected_current = staticmethod(require_expected_current)

    def _run_callback(self, scope, callback, *args, **kwargs):
        return current_projection(self).run_callback(scope, callback, *args, **kwargs)

    def get_operation(self, operation_id):
        identity(operation_id)
        current = self.get_current_operation(operation_id)
        return (
            None
            if current is None
            else next(
                op for op in current.operations if op.record.payload["operation_id"] == operation_id
            )
        )

    def get_for_connection(self, connection_id, authorization_profile_id):
        """Resolve the one canonical identity, including a settled absent predecessor."""
        validate_connection_id(connection_id)
        with self._snapshot():
            authorization_id = self.authorization_id_for_connection(
                connection_id, authorization_profile_id
            )
            return None if authorization_id is None else self._read_snapshot(authorization_id)

    @source_command
    def prepare(self, *, scope, operation, approval):
        with self._mutation(scope):
            if (
                type(operation) is not OAuthAuthorizationOperation
                or type(approval) is not OAuthMetadataDiscoveryApproval
            ):
                raise AuthorizationCeremonyConflict
            self._join(operation, approval)
            payload = operation_reserved_event(operation)
            original = self._reservation(operation.payload["operation_id"])
            if original is not None:
                # Exact historical replay cannot decide, consume, extend or revive.
                snapshot = self.get_current_operation(operation.payload["operation_id"])
                historical = next(
                    (
                        a
                        for a in snapshot.approvals
                        if a.payload["approval_id"] == approval.payload["approval_id"]
                    ),
                    None,
                )
                prepared = next(
                    (
                        e
                        for e in snapshot.preparation_events
                        if e.event_type == APPROVAL_TRANSITIONED_EVENT
                        and e.payload["approval_id"] == approval.payload["approval_id"]
                    ),
                    None,
                )
                if (
                    original.payload != payload
                    or prepared is None
                    or prepared.payload != approval_event(None, approval)
                    or historical is None
                ):
                    raise AuthorizationCeremonyConflict
                return snapshot
            if approval.payload["state"] != "prepared":
                raise AuthorizationCeremonyConflict
            current = self.get_current(operation.payload["authorization_id"])
            self._require_slot(operation, current)
            self._require_live(scope, operation, approval)
            self._append(OPERATION_RESERVED_EVENT, payload)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(None, approval))
            op = replay_operation_event(None, OPERATION_RESERVED_EVENT, payload)
            self._append(
                OPERATION_STAGED_EVENT,
                operation_staged_event(
                    op,
                    successor="discovery_approval",
                    commitment_digest=approval.digest,
                ),
            )
            return self.get_current_operation(operation.payload["operation_id"])

    @source_command
    def prepare_ceremony(self, *, scope, expected_operation, approval):
        with self._mutation(scope):
            if (
                type(expected_operation) is not OAuthOperationSnapshot
                or type(approval) is not OAuthCeremonyApproval
            ):
                raise AuthorizationCeremonyConflict
            current = self.get_current_operation(approval.payload["operation_id"])
            if (
                current is None
                or current.lease.unresolved
                or current.lease.operation_id != approval.payload["operation_id"]
                or expected_operation not in current.operations
                or expected_operation.state.stage != "discovering"
                or approval.payload["state"] != "prepared"
                or any(
                    a.payload["approval_id"] == approval.payload["approval_id"]
                    or (
                        a.payload["operation_id"] == approval.payload["operation_id"]
                        and a.payload["phase"] == "browser_ceremony"
                    )
                    for a in current.approvals
                )
            ):
                raise AuthorizationCeremonyConflict
            self._join(expected_operation.record, approval)
            approval.require_discovery(
                operation=expected_operation,
                discovery_approval=_operation_approval(
                    current.approvals, current.lease.operation_id, "metadata_discovery"
                ),
                effects=current.effects,
            )
            self._require_live(scope, expected_operation.record, approval)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(None, approval))
            self._append(
                OPERATION_STAGED_EVENT,
                operation_staged_event(
                    expected_operation,
                    successor="ceremony_approval",
                    commitment_digest=approval.digest,
                ),
            )
            return self.get_current(current.authorization_id)

    @source_command
    def decide(self, *, scope, expected, successor, presenter_proof_digest=None):
        with self._mutation(scope):
            if successor not in ("approved", "denied"):
                raise AuthorizationCeremonyConflict
            current, operation = self._require_approval(expected)
            replacement = expected.transition(
                expected=expected,
                successor=successor,
                presenter_proof_digest=presenter_proof_digest,
            )
            self._require_live(scope, operation.record, expected)
            if self._run_callback(scope, self._decision, expected, replacement, scope) is not None:
                raise AuthorizationCeremonyConflict
            self._require_live(scope, operation.record, expected)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(expected, replacement))
            return self.get_current(current.authorization_id)

    @source_command
    def consume(self, *, scope, expected, browser_reservation=None):
        with self._mutation(scope):
            current, operation = self._require_approval(expected)
            replacement = expected.transition(expected=expected, successor="consumed")
            if expected.payload["phase"] == "browser_ceremony":
                if type(browser_reservation) is not tuple or len(browser_reservation) != 2:
                    raise AuthorizationCeremonyConflict
                pending, invocation = browser_reservation
                if (
                    type(pending) is not OAuthPendingAttempt
                    or type(invocation) is not OAuthCeremonyEffect
                    or invocation.kind != "browser_launch"
                    or pending.payload["generation"] != 1 + current.maximum_generation
                ):
                    raise AuthorizationCeremonyConflict
                next_operation = OAuthOperationSnapshot(
                    operation.record,
                    operation.state.advance(
                        expected=operation.state,
                        successor="pending_callback",
                    ),
                )
                invocation.require_parents(next_operation, replacement, pending)
            elif browser_reservation is not None:
                raise AuthorizationCeremonyConflict
            self._require_live(scope, operation.record, expected)
            if (
                self._run_callback(scope, self._start, operation.record, expected, scope)
                is not None
            ):
                raise AuthorizationCeremonyConflict
            self._require_live(scope, operation.record, expected)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(expected, replacement))
            self._append(
                OPERATION_STAGED_EVENT,
                operation_staged_event(
                    operation,
                    successor=_CONSUMED_STAGES[expected.payload["phase"]],
                    commitment_digest=replacement.digest,
                ),
            )
            if expected.payload["phase"] == "metadata_discovery":
                successor = current.lifecycle.begin(expected=current.lifecycle)
                self._append(_LIFECYCLE, self._lifecycle_event(current, operation, successor))
            else:
                kind, value = effect_event(invocation, pending=pending)
                self._append(kind, value)
                self._append(CUSTODY_RESERVED, reserve_pending_event(next_operation, pending))
            return self.get_current_operation(operation.record.payload["operation_id"])

    @source_command
    def admit_callback(self, *, scope, expected_operation, pending, callback, require_received):
        """CAS consumes state once, after exact private receipt and current parent checks."""
        if type(callback) is not OAuthCallbackAdmission or not callable(require_received):
            raise AuthorizationCeremonyConflict
        with self._mutation(scope):
            current = self.get_current_operation(expected_operation.record.payload["operation_id"])
            if (
                current is None
                or expected_operation not in current.operations
                or current.lease.operation_id != expected_operation.record.payload["operation_id"]
                or current.lease.unresolved
                or expected_operation.state.stage != "pending_callback"
            ):
                raise AuthorizationCeremonyConflict
            approval = _operation_approval(current.approvals, current.lease.operation_id)
            self._require_live(scope, expected_operation.record, approval)
            self._require_callback(
                callback, expected_operation, approval, pending, current.effects, current.custody
            )
            if (
                not 0
                <= time.time_ns() // 1_000_000 - callback.payload["received_at_epoch_ms"]
                < 30000
            ):
                raise AuthorizationCeremonyConflict
            if (
                self._run_callback(
                    scope, require_received, expected_operation, pending, callback, scope
                )
                is not None
            ):
                raise AuthorizationCeremonyConflict
            self._require_live(scope, expected_operation.record, approval)
            self._append(
                OPERATION_STAGED_EVENT,
                operation_staged_event(
                    expected_operation,
                    successor="exchanging",
                    commitment_digest=callback.digest,
                    callback=callback,
                ),
            )
            return self.get_current(current.authorization_id)

    @staticmethod
    def _require_callback(callback, operation, approval, pending, effects, custody):
        callback.require_parents(operation, approval, pending)
        owned = tuple(
            e
            for e in effects
            if e.record.payload["operation_id"] == callback.payload["operation_id"]
        )
        if (
            len(owned) != 3
            or any(
                e.state.stage != "traced" or e.trace["terminal_state"] != "succeeded" for e in owned
            )
            or owned[-1].pending != pending
            or not any(
                item.record["operation_id"] == callback.payload["operation_id"]
                and item.record["bundle_kind"] == "pending"
                and item.state.status == "written"
                for item in custody
            )
        ):
            raise AuthorizationCeremonyConflict

    @source_command
    def cancel_before_exchange(self, *, scope, expected_operation, diagnostic_code):
        """Explicit local cleanup. Unknown/future effect facts prevent proving absence."""
        with self._mutation(scope):
            if type(expected_operation) is not OAuthOperationSnapshot:
                raise AuthorizationCeremonyConflict
            current = self.get_current_operation(expected_operation.record.payload["operation_id"])
            if (
                current is None
                or expected_operation not in current.operations
                or (current.lease.operation_id != expected_operation.record.payload["operation_id"])
            ):
                raise AuthorizationCeremonyConflict
            if any(
                type(e.record) is OAuthCeremonyEffect
                and e.record.kind == "code_exchange"
                and e.record.payload["operation_id"] == current.lease.operation_id
                and e.state.dispatched
                for e in current.effects
            ):
                raise AuthorizationCeremonyConflict
            if any(
                item.record["operation_id"] == current.lease.operation_id
                and item.state.status != "proven_deleted"
                for item in current.custody
            ):
                raise AuthorizationCeremonyConflict
            interrupt_metadata_effects(self, current, current.lease.operation_id)
            approval = _operation_approval(current.approvals, current.lease.operation_id)
            if diagnostic_code == "denied" and approval.payload["state"] != "denied":
                raise AuthorizationCeremonyConflict
            if (
                diagnostic_code == "expired"
                and time.time_ns() // 1_000_000 < approval.payload["deadline_epoch_ms"]
            ):
                raise AuthorizationCeremonyConflict
            if approval.payload["state"] in ("prepared", "approved"):
                successor = "expired" if diagnostic_code == "expired" else "invalidated"
                replacement = approval.transition(expected=approval, successor=successor)
                self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(approval, replacement))
                approval = replacement
            evidence = self._absence_digest(expected_operation, approval, diagnostic_code)
            self._append(
                OPERATION_SETTLED_EVENT,
                operation_settled_event(
                    expected_operation,
                    outcome="no_effect",
                    diagnostic_code=diagnostic_code,
                    evidence_digest=evidence,
                ),
            )
            if current.lifecycle.state == "authorizing":
                successor = current.lifecycle.restore_no_effect(
                    expected=current.lifecycle,
                    predecessor=expected_operation.record.payload["predecessor_state"],
                )
                self._append(
                    _LIFECYCLE,
                    self._lifecycle_event(current, expected_operation, successor, diagnostic_code),
                )
            return self.get_current(current.authorization_id)

    def rebuild(self, *, scope, authorization_id):
        with self._mutation(scope):
            current_projection(self).rebuild(authorization_id)
            return self.get_current(authorization_id)

    def _require_approval(self, expected):
        if type(expected) not in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval):
            raise AuthorizationCeremonyConflict
        current = self.get_current_operation(expected.payload["operation_id"])
        if (
            current is None
            or expected not in current.approvals
            or current.lease.operation_id != expected.payload["operation_id"]
        ):
            raise AuthorizationCeremonyConflict
        operation = next(
            op
            for op in current.operations
            if op.record.payload["operation_id"] == current.lease.operation_id
        )
        if operation.state.stage != _REVIEW_STAGES[expected.payload["phase"]]:
            raise AuthorizationCeremonyConflict
        return current, operation

    def _require_live(self, scope, operation, approval):
        self._unexpired(operation, approval)
        self._require_current_parents(scope, operation, approval)
        self._unexpired(operation, approval)

    @source_command
    def require_current_parents(self, *, scope, expected_operation, approval):
        """Check exact saved authority for local completion, without admitting dispatch."""
        with self._mutation(scope):
            if type(expected_operation) is not OAuthOperationSnapshot:
                raise AuthorizationCeremonyConflict
            value = expected_operation.record.payload
            current = self.get_current_operation(value["operation_id"])
            if (
                current is None
                or expected_operation not in current.operations
                or current.lease.operation_id != value["operation_id"]
                or current.lease.unresolved
                or operation_authority(current.approvals, expected_operation, current.binding)
                != approval
            ):
                raise AuthorizationCeremonyConflict
            self._require_current_parents(scope, expected_operation.record, approval)

    def _require_current_parents(self, scope, operation, approval):
        """Local completion can outlive the dispatch budget, never its authority parents."""
        value = operation.payload
        snapshot = self.get_current(value["authorization_id"])
        if snapshot is not None and snapshot.disconnect_requested:
            raise AuthorizationCeremonyConflict
        self.require_current_connection(operation)
        if self._run_callback(scope, self._parents, operation, approval, scope) is not None:
            raise AuthorizationCeremonyConflict

    def require_current_connection(self, operation):
        """Read the exact connection bound by an operation inside its writer/snapshot."""
        value = operation.payload
        connection, revision = self._current_connection(value["connection_id"])
        if (
            revision != value["expected_connection_revision"]
            or connection_binding_digest(connection) != value["connection_binding_digest"]
        ):
            raise AuthorizationCeremonyConflict
        return connection

    @staticmethod
    def _unexpired(operation, approval):
        now = time.time_ns() // 1_000_000
        if type(approval) is OAuthCeremonyApproval and approval.payload["state"] == "consumed":
            if (
                not approval.payload["issued_at_epoch_ms"]
                <= now
                < operation.payload["deadline_epoch_ms"]
            ):
                raise AuthorizationCeremonyConflict
            return
        if (
            not 0 < approval.payload["deadline_epoch_ms"] - now <= 120_000
            or now < approval.payload["issued_at_epoch_ms"]
            or now >= operation.payload["deadline_epoch_ms"]
        ):
            raise AuthorizationCeremonyConflict

    def _require_slot(self, operation, current):
        value = operation.payload
        if current is not None and current.disconnect_requested != (
            value["operation_kind"] == "disconnect"
        ):
            raise AuthorizationCeremonyConflict
        state = ExternalAuthorizationState() if current is None else current.lifecycle
        lease = ExternalAuthorizationLease() if current is None else current.lease
        reserved = self._reserve_lease(
            operation, state, lease, () if current is None else current.operations
        )
        if reserved.generation != value["lease_generation"]:
            raise AuthorizationCeremonyConflict
        if current is not None and current.pointer is not None:
            self._require_resources_idle(
                current.pointer["binding_digest"],
                replacement=value["operation_kind"] in ("reauthorize", "disconnect"),
            )
        current_projection(self).require_identity(operation)

    @staticmethod
    def _reserve_lease(operation, state, lease, operations):
        value = operation.payload
        if (
            value["predecessor_state"] != state.state
            or value["expected_authorization_revision"] != state.revision
            or value["operation_kind"] not in ("authorize", "reauthorize", "refresh", "disconnect")
            or (
                value["operation_kind"] != "disconnect"
                and (value["operation_kind"] == "authorize") != (state.state == "absent")
            )
            or (value["operation_kind"] == "refresh" and state.state != "ready")
        ):
            raise AuthorizationCeremonyConflict
        if lease.unresolved:
            predecessor = next(
                (o for o in operations if o.record.payload["operation_id"] == lease.operation_id),
                None,
            )
            if (
                value["operation_kind"] not in ("reauthorize", "disconnect")
                or state.state != "outcome_unknown"
                or predecessor is None
            ):
                raise AuthorizationCeremonyConflict
            return lease.replace_unresolved(
                expected=lease,
                operation_id=value["operation_id"],
                predecessor_id=predecessor.record.payload["operation_id"],
                predecessor_state=predecessor.state,
            )
        return lease.reserve(expected=lease, operation_id=value["operation_id"])

    @source_command
    def validate_candidate(self, *, scope, expected_operation, candidate, require_evidence):
        return ceremony_credentials.validate_candidate(
            self,
            scope=scope,
            expected_operation=expected_operation,
            candidate=candidate,
            require_evidence=require_evidence,
        )

    @source_command
    def publish_candidate(self, *, scope, validation, require_evidence):
        return ceremony_credentials.publish_candidate(
            self, scope=scope, validation=validation, require_evidence=require_evidence
        )

    @source_command
    def recover_candidate(self, *, scope, validation, require_evidence, require_recovery):
        return ceremony_credentials.publish_candidate(
            self,
            scope=scope,
            validation=validation,
            require_evidence=require_evidence,
            require_recovery=require_recovery,
        )

    @source_command
    def settle_published(self, *, scope, expected_operation):
        return ceremony_credentials.settle_published(
            self, scope=scope, expected_operation=expected_operation
        )

    @source_command
    def record_exchange_failure(
        self,
        *,
        scope,
        expected_operation,
        candidate,
        diagnostic_code,
        protocol_error_code=None,
        require_evidence,
    ):
        return ceremony_credentials.record_exchange_failure(
            self,
            scope=scope,
            expected_operation=expected_operation,
            candidate=candidate,
            diagnostic_code=diagnostic_code,
            protocol_error_code=protocol_error_code,
            require_evidence=require_evidence,
        )

    @staticmethod
    def _require_published(current, operation):
        op_id = operation.record.payload["operation_id"]
        if (
            current.binding is None
            or current.pointer is None
            or not any(
                v.payload["operation_id"] == op_id
                and v.digest == current.pointer["validation_fact_digest"]
                for v in current.validations
            )
            or any(
                c.record["operation_id"] == op_id
                and c.record["bundle_kind"] == "pending"
                and c.state.status != "proven_deleted"
                for c in current.custody
            )
        ):
            raise AuthorizationCeremonyConflict

    @staticmethod
    def _join(operation, approval):
        value, parents = operation.payload, approval.payload["parents"]
        if (
            any(
                approval.payload[field] != value[field]
                for field in ("operation_id", "authorization_id")
            )
            or any(
                parents[field] != value[field]
                for field in (
                    "connection_id",
                    "connection_binding_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
            or parents["connection_revision"] != value["expected_connection_revision"]
            or approval.payload["deadline_epoch_ms"] > value["deadline_epoch_ms"]
        ):
            raise AuthorizationCeremonyConflict

    @staticmethod
    def _absence_digest(operation, approval, diagnostic_code):
        return value_digest(
            "connection.authorization.oauth.pre_exchange_absence.v1",
            {
                "operation_record_digest": operation.record.digest,
                "operation_revision": operation.state.revision,
                "approval_record_digest": approval.digest,
                "lease_generation": operation.record.payload["lease_generation"],
                "diagnostic_code": diagnostic_code,
            },
        )

    @staticmethod
    def _replay_lifecycle(current, operation, payload, *, binding=None, no_effect_target=None):
        v = record(bounded_value(payload, maximum_bytes=4096), _LIFECYCLE_FIELDS)
        if (
            operation is None
            or any(
                type(v[f]) is not int
                for f in ("schema_version", "revision", "expected_revision", "generation")
            )
            or (
                v["schema_version"] != 1
                or v["generation"] != (0 if binding is None else binding["generation"])
                or v["binding_digest"]
                != (None if binding is None else value_digest(BINDING_SCHEMA_ID, binding))
                or v["subject_id"] != v["authorization_id"]
                or v["expected_revision"] != current.revision
                or v["from_state"] != current.state
            )
        ):
            raise AuthorizationCeremonyUnavailable
        if (
            v["to_state"] == "authorizing"
            and operation.state.stage == "discovering"
            and v["diagnostic_code"] is None
        ):
            result = current.begin(expected=current)
        elif (
            v["to_state"] == "refreshing"
            and operation.state.kind == "refresh"
            and operation.state.stage == "refreshing"
            and v["diagnostic_code"] is None
        ):
            result = current.begin_refresh(expected=current)
        elif operation.state.stage == "settled" and operation.state.outcome == "no_effect":
            target = (
                no_effect_target
                if operation.state.kind == "refresh"
                else operation.record.payload["predecessor_state"]
            )
            if v["to_state"] != target:
                raise AuthorizationCeremonyUnavailable
            result = current.restore_no_effect(expected=current, predecessor=v["to_state"])
        elif (
            operation.state.kind == "disconnect"
            and operation.state.stage == "settled"
            and operation.state.outcome == "succeeded"
            and binding is None
            and v["to_state"] == "disconnected"
            and v["diagnostic_code"] == "credentials_removed"
        ):
            result = current.disconnect(expected=current)
        elif (
            operation.state.stage == "settled"
            and operation.state.outcome == "succeeded"
            and binding is not None
        ):
            result = current.settle(expected=current, outcome="succeeded")
            if v["to_state"] != result.state or v["diagnostic_code"] != "completed":
                raise AuthorizationCeremonyUnavailable
        elif operation.state.stage == "settled" and operation.state.outcome in (
            "action_required",
            "outcome_unknown",
        ):
            result = current.settle(expected=current, outcome=operation.state.outcome)
            if v["to_state"] != result.state:
                raise AuthorizationCeremonyUnavailable
        else:
            raise AuthorizationCeremonyUnavailable
        if v["revision"] != result.revision:
            raise AuthorizationCeremonyUnavailable
        return result

    @staticmethod
    def _lifecycle_event(current, operation, successor, diagnostic_code=None):
        return {
            "schema_version": 1,
            "subject_id": current.authorization_id,
            "revision": successor.revision,
            "expected_revision": current.lifecycle.revision,
            "authorization_id": current.authorization_id,
            "operation_id": operation.record.payload["operation_id"],
            "from_state": current.lifecycle.state,
            "to_state": successor.state,
            "binding_digest": None
            if current.binding is None
            else value_digest(BINDING_SCHEMA_ID, current.binding),
            "generation": 0 if current.binding is None else current.binding["generation"],
            "diagnostic_code": diagnostic_code,
        }

    def _append(self, kind, payload):
        projection = getattr(self, "_projection", None)
        if projection is not None:
            return projection.append(kind, payload)
        from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
            REQUESTED,
        )

        if kind == REQUESTED:
            return self._events.append(
                event_type=kind,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
        reservation = (
            payload
            if kind == OPERATION_RESERVED_EVENT
            else self._reservation(payload["operation_id"]).payload
        )
        return self._events.append(
            event_type=kind,
            source=OPERATION_EVENT_SOURCE,
            actor_id=(
                "ai.branespace.core.connections"
                if reservation["operation_kind"] == "refresh"
                else "local.node.operator"
            ),
            payload=payload,
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except (
            TransactionOutcomeUnknownError,
            AuthorizationCeremonyUnavailable,
            AuthorizationCeremonyConflict,
        ):
            raise
        except Exception:
            raise AuthorizationCeremonyUnavailable from None
