"""Canonical OAuth ceremonies with one leased writer and explicit host participants."""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from itertools import islice

from branespace.data_layer.sqlite.governance.authorizations.ceremony_graph import (
    AuthorizationCeremonyGraph,
)
from branespace.data_layer.sqlite.governance.authorizations.custody import (
    CUSTODY_RESERVED,
    reserve_pending_event,
)
from branespace.data_layer.sqlite.governance.authorizations.metadata_effects import (
    interrupt_metadata_effects,
)
from branespace.data_layer.sqlite.governance.authorizations.publications import BINDING_PUBLISHED
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
    validate_connection_id,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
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
    approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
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
    digest,
    identity,
    parse_protocol_json,
    record,
    value_digest,
)

from . import ceremony_credentials
from .ceremony_read_memo import lookup_unchanged, replay_unchanged, replayed_fact_prefix
from .ceremony_records import (
    _CONSUMED_STAGES,
    _LIFECYCLE,
    _LIFECYCLE_FIELDS,
    _REVIEW_STAGES,
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
    _operation_approval,
)
from .ceremony_replay import replay_ceremony


class SQLiteAuthorizationCeremonyStore:
    def __init__(
        self,
        connection,
        *,
        transactions,
        require_parents_current,
        require_presenter_decision,
        require_coordinator_start,
    ):
        self._db, self._transactions = connection, transactions
        self._read_scope = self._read_cache = None
        self._parents = require_parents_current
        self._decision, self._start = require_presenter_decision, require_coordinator_start
        if not all(callable(p) for p in (self._parents, self._decision, self._start)):
            raise AuthorizationCeremonyUnavailable
        self._events, self._graph = (
            SQLiteEventStore(connection),
            AuthorizationCeremonyGraph(connection),
        )

    def get_authorization(self, authorization_id):
        identity(authorization_id)
        with self._snapshot():
            return self._read_snapshot(authorization_id)

    def get_for_binding_digest(self, binding_digest):
        """Locate an exact publication, then replay and require its current pointer."""
        digest(binding_digest)
        with self._snapshot():
            rows = self._db.execute(
                "SELECT json_extract(payload_json, '$.authorization_id') AS identity FROM events "
                "WHERE event_type = ? AND json_extract(payload_json, '$.binding_digest') = ? LIMIT 2",
                (BINDING_PUBLISHED, binding_digest),
            ).fetchall()
            if len(rows) > 1:
                raise AuthorizationCeremonyUnavailable
            if not rows:
                return None
            snapshot = self._read_snapshot(rows[0]["identity"])
            if (
                snapshot is None
                or snapshot.binding is None
                or snapshot.pointer is None
                or snapshot.pointer["binding_digest"] != binding_digest
            ):
                return None
            return snapshot

    def get_operation(self, operation_id):
        identity(operation_id)
        with self._snapshot():
            event = self._reservation(operation_id)
            if event is None:
                return None
            snapshot = self._read_snapshot(event.payload["authorization_id"])
            return next(
                op
                for op in snapshot.operations
                if op.record.payload["operation_id"] == operation_id
            )

    def get_for_connection(self, connection_id, authorization_profile_id):
        """Resolve the one canonical identity, including a settled absent predecessor."""
        validate_connection_id(connection_id)
        with self._snapshot():
            authorization_id = self.authorization_id_for_connection(
                connection_id, authorization_profile_id
            )
            return None if authorization_id is None else self._read_snapshot(authorization_id)

    def authorization_id_for_connection(self, connection_id, authorization_profile_id):
        """Read a unique canonical lookup coordinate; this does not prove readiness."""
        validate_connection_id(connection_id)
        with self._snapshot():
            return lookup_unchanged(self, connection_id, authorization_profile_id)

    def _lookup_authorization_id(self, connection_id, authorization_profile_id):
        identities = set()
        rows = self._db.execute(
            "SELECT * FROM events WHERE event_type = ? AND "
            "(json_extract(payload_json, '$.connection_id') = ? OR "
            "json_extract(payload_json, '$.operation_record.connection_id') = ?)",
            (OPERATION_RESERVED_EVENT, connection_id, connection_id),
        )
        for row in rows:
            fact = event_from_row(row)
            if (fact.source, fact.actor_id) != (
                OPERATION_EVENT_SOURCE,
                "ai.branespace.core.connections"
                if fact.payload.get("operation_kind") == "refresh"
                else "local.node.operator",
            ):
                raise AuthorizationCeremonyUnavailable
            value = replay_operation_event(
                None,
                OPERATION_RESERVED_EVENT,
                parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
            ).record.payload
            if value["authorization_profile_id"] == authorization_profile_id:
                identities.add(value["authorization_id"])
        if len(identities) > 1:
            raise AuthorizationCeremonyUnavailable
        return None if not identities else identities.pop()

    def find_pending_callback(self, state_digest):
        """State hash locates an attempt only; the caller still must prove issuer and state."""
        digest(state_digest)
        with self._snapshot():
            rows = self._db.execute(
                "SELECT DISTINCT json_extract(payload_json, '$.authorization_id') AS authorization_id "
                "FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.pending_record.state_digest') = ? LIMIT 2",
                (EFFECT_RESERVED_EVENT, state_digest),
            ).fetchall()
            if len(rows) != 1:
                raise AuthorizationCeremonyUnavailable
            current = self._read(rows[0]["authorization_id"])[0]
            candidates = tuple(
                e
                for e in current.effects
                if e.pending is not None
                and e.pending.payload["state_digest"] == state_digest
                and e.record.kind == "browser_launch"
            )
            if len(candidates) != 1 or current.lease.unresolved:
                raise AuthorizationCeremonyUnavailable
            pending = candidates[0].pending
            op = next(
                o
                for o in current.operations
                if o.record.payload["operation_id"] == pending.payload["operation_id"]
            )
            if (
                op.state.stage != "pending_callback"
                or current.lease.operation_id != pending.payload["operation_id"]
            ):
                raise AuthorizationCeremonyUnavailable
            return current, pending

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
                snapshot = self._read(operation.payload["authorization_id"])[0]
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
                        for e in self._facts(snapshot.authorization_id)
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
            current = self._read(operation.payload["authorization_id"])[0]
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
            return self._read(operation.payload["authorization_id"], repair=True)[0]

    def prepare_ceremony(self, *, scope, expected_operation, approval):
        with self._mutation(scope):
            if (
                type(expected_operation) is not OAuthOperationSnapshot
                or type(approval) is not OAuthCeremonyApproval
            ):
                raise AuthorizationCeremonyConflict
            current = self._read(approval.payload["authorization_id"])[0]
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
            return self._read(current.authorization_id, repair=True)[0]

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
            if self._decision(expected, replacement, scope) is not None:
                raise AuthorizationCeremonyConflict
            self._require_live(scope, operation.record, expected)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(expected, replacement))
            return self._read(current.authorization_id)[0]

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
                    or pending.payload["generation"]
                    != 1
                    + max(
                        (c.record["generation"] for c in current.custody),
                        default=0,
                    )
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
            if self._start(operation.record, expected, scope) is not None:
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
            return self._read(current.authorization_id, repair=browser_reservation is not None)[0]

    def admit_callback(self, *, scope, expected_operation, pending, callback, require_received):
        """CAS consumes state once, after exact private receipt and current parent checks."""
        if type(callback) is not OAuthCallbackAdmission or not callable(require_received):
            raise AuthorizationCeremonyConflict
        with self._mutation(scope):
            current = self._read(expected_operation.record.payload["authorization_id"])[0]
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
            if require_received(expected_operation, pending, callback, scope) is not None:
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
            return self._read(current.authorization_id)[0]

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

    def cancel_before_exchange(self, *, scope, expected_operation, diagnostic_code):
        """Explicit local cleanup. Unknown/future effect facts prevent proving absence."""
        with self._mutation(scope):
            if type(expected_operation) is not OAuthOperationSnapshot:
                raise AuthorizationCeremonyConflict
            current = self._read(expected_operation.record.payload["authorization_id"])[0]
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
            return self._read(current.authorization_id)[0]

    def rebuild(self, *, scope, authorization_id):
        with self._mutation(scope):
            if self._read(authorization_id, repair=True)[0] is None:
                raise AuthorizationCeremonyConflict
            return self._read(authorization_id)[0]

    def _require_approval(self, expected):
        if type(expected) not in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval):
            raise AuthorizationCeremonyConflict
        current = self._read(expected.payload["authorization_id"])[0]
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

    def _require_current_parents(self, scope, operation, approval):
        """Local completion can outlive the dispatch budget, never its authority parents."""
        value = operation.payload
        snapshot = self._read(value["authorization_id"])[0]
        if snapshot is not None and snapshot.disconnect_requested:
            raise AuthorizationCeremonyConflict
        connection, revision = SQLiteConnectionStore(self._db).get_active_with_event_revision(
            value["connection_id"]
        )
        if (
            revision != value["expected_connection_revision"]
            or connection_binding_digest(connection) != value["connection_binding_digest"]
        ):
            raise AuthorizationCeremonyConflict
        if self._parents(operation, approval, scope) is not None:
            raise AuthorizationCeremonyConflict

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
            from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
                require_no_active_resource_uses,
            )

            require_no_active_resource_uses(
                self._db,
                self._transactions,
                current.pointer["binding_digest"],
                replacement=value["operation_kind"] in ("reauthorize", "disconnect"),
            )
        self._require_single_identity(operation)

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

    def _require_single_identity(self, operation):
        value = operation.payload
        rows = self._db.execute(
            "SELECT * FROM events WHERE event_type = ? AND "
            "(json_extract(payload_json, '$.connection_id') = ? OR "
            "json_extract(payload_json, '$.operation_record.connection_id') = ?)",
            (OPERATION_RESERVED_EVENT, value["connection_id"], value["connection_id"]),
        )
        for row in rows:
            fact = event_from_row(row)
            if (fact.source, fact.actor_id) != (
                OPERATION_EVENT_SOURCE,
                "ai.branespace.core.connections"
                if fact.payload.get("operation_kind") == "refresh"
                else "local.node.operator",
            ):
                raise AuthorizationCeremonyUnavailable
            old = replay_operation_event(
                None,
                OPERATION_RESERVED_EVENT,
                parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
            ).record.payload
            if (
                old["authorization_profile_id"] == value["authorization_profile_id"]
                and old["authorization_id"] != value["authorization_id"]
            ):
                raise AuthorizationCeremonyConflict

    def validate_candidate(self, *, scope, expected_operation, candidate, require_evidence):
        return ceremony_credentials.validate_candidate(
            self,
            scope=scope,
            expected_operation=expected_operation,
            candidate=candidate,
            require_evidence=require_evidence,
        )

    def publish_candidate(self, *, scope, validation, require_evidence):
        return ceremony_credentials.publish_candidate(
            self, scope=scope, validation=validation, require_evidence=require_evidence
        )

    def recover_candidate(self, *, scope, validation, require_evidence, require_recovery):
        return ceremony_credentials.publish_candidate(
            self,
            scope=scope,
            validation=validation,
            require_evidence=require_evidence,
            require_recovery=require_recovery,
        )

    def settle_published(self, *, scope, expected_operation):
        return ceremony_credentials.settle_published(
            self, scope=scope, expected_operation=expected_operation
        )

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

    def _reservation(self, operation_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE event_type = ? AND (json_extract(payload_json, '$.operation_id') = ? "
            "OR json_extract(payload_json, '$.operation_record.operation_id') = ?) ORDER BY sequence LIMIT 2",
            (OPERATION_RESERVED_EVENT, operation_id, operation_id),
        ).fetchall()
        if len(rows) > 1:
            raise AuthorizationCeremonyUnavailable
        return None if not rows else event_from_row(rows[0])

    def _facts(self, authorization_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE json_extract(payload_json, '$.authorization_id') = ? "
            "OR json_extract(payload_json, '$.operation_record.authorization_id') = ? ORDER BY sequence",
            (authorization_id, authorization_id),
        )
        prefix = replayed_fact_prefix(self, authorization_id)
        if prefix is not None:
            return prefix + tuple(event_from_row(row) for row in islice(rows, len(prefix), None))
        return tuple(event_from_row(row) for row in rows)

    @contextmanager
    def coherent_reads(self, scope):
        """Reuse canonical replay only inside this exact writer, until any local write."""
        self._transactions.require_active_for_connection(scope, connection=self._db)
        if self._read_scope is not None:
            raise AuthorizationCeremonyConflict
        self._read_scope = scope
        try:
            yield
        finally:
            self._read_scope = self._read_cache = None

    def _read_snapshot(self, authorization_id):
        """Public reads need no detached copy of the retained replay's Event history."""
        if (
            self._read_scope is not None
            or type(self) is not SQLiteAuthorizationCeremonyStore
            or "_read" in vars(self)
            or "_replay" in vars(self)
        ):
            return self._read(authorization_id)[0]
        return replay_unchanged(self, authorization_id, replay_ceremony, snapshot_only=True)

    def _read(self, authorization_id, *, repair=False):
        key = None
        if self._read_scope is not None:
            self._transactions.require_active_for_connection(self._read_scope, connection=self._db)
            key = (authorization_id, self._db.total_changes)
            if not repair and self._read_cache is not None and self._read_cache[0] == key:
                return self._read_cache[1]
        result = self._replay(authorization_id, repair=repair)
        if key is not None:
            self._read_cache = ((authorization_id, self._db.total_changes), result)
        return result

    def _replay(self, authorization_id, *, repair=False):
        if repair or type(self) is not SQLiteAuthorizationCeremonyStore:
            return replay_ceremony(self, authorization_id, repair=repair)
        return replay_unchanged(self, authorization_id, replay_ceremony)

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

    @contextmanager
    def _snapshot(self):
        owns = not self._db.in_transaction
        with self._boundary():
            try:
                if owns:
                    self._db.execute("BEGIN")
                yield
            finally:
                if owns and self._db.in_transaction:
                    self._db.execute("ROLLBACK")

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        with self._boundary():
            self._db.execute("SAVEPOINT authorization_ceremony_mutation")
            try:
                yield
                self._db.execute("RELEASE SAVEPOINT authorization_ceremony_mutation")
            except BaseException:
                try:
                    self._db.execute("ROLLBACK TO SAVEPOINT authorization_ceremony_mutation")
                    self._db.execute("RELEASE SAVEPOINT authorization_ceremony_mutation")
                except sqlite3.Error:
                    raise TransactionRollbackOutcomeUnknownError(
                        "authorization_ceremony_rollback_unknown"
                    ) from None
                raise
