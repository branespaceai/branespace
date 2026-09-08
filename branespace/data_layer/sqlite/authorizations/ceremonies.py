"""Canonical first-phase ceremony journal; no transport, credentials or presenter.

The required host participants admit current parents and trusted decisions.
Consumption only starts the finite coordinator; it is not an effect grant or a
dispatch marker. No timeout or idempotent readback starts it a second time.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass

from branespace.data_layer.sqlite.authorizations.ceremony_graph import AuthorizationCeremonyGraph
from branespace.data_layer.sqlite.authorizations.metadata_effects import (
    MetadataEffectReplay,
    interrupt_metadata_effects,
)
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
    validate_connection_id,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
    replay_approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._approvals import (
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._effect_events import (
    EFFECT_EVENT_FIELDS,
    OAuthMetadataEffectSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_EVENTS,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    OAuthOperationSnapshot,
    operation_reserved_event,
    operation_settled_event,
    operation_staged_event,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    bounded_value,
    identity,
    parse_protocol_json,
    record,
    value_digest,
)

_LIFECYCLE = "kernel.connection_authorization.oauth.lifecycle.transitioned"
_LIFECYCLE_FIELDS = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "authorization_id",
        "operation_id",
        "from_state",
        "to_state",
        "binding_digest",
        "generation",
        "diagnostic_code",
    )
)


class AuthorizationCeremonyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("authorization_ceremony_unavailable")


class AuthorizationCeremonyConflict(RuntimeError):
    def __init__(self):
        super().__init__("authorization_ceremony_conflict")


@dataclass(frozen=True, slots=True)
class AuthorizationCeremonySnapshot:
    authorization_id: str
    lifecycle: ExternalAuthorizationState
    lease: ExternalAuthorizationLease
    operations: tuple[OAuthOperationSnapshot, ...]
    approvals: tuple[OAuthMetadataDiscoveryApproval, ...]
    effects: tuple[OAuthMetadataEffectSnapshot, ...] = ()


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
            return self._read(authorization_id)[0]

    def get_operation(self, operation_id):
        identity(operation_id)
        with self._snapshot():
            event = self._reservation(operation_id)
            if event is None:
                return None
            snapshot = self._read(event.payload["authorization_id"])[0]
            return next(
                op
                for op in snapshot.operations
                if op.record.payload["operation_id"] == operation_id
            )

    def get_for_connection(self, connection_id, authorization_profile_id):
        """Resolve the one canonical identity, including a settled absent predecessor."""
        validate_connection_id(connection_id)
        with self._snapshot():
            identities = set()
            rows = self._db.execute(
                "SELECT * FROM events WHERE event_type = ? AND "
                "(json_extract(payload_json, '$.connection_id') = ? OR "
                "json_extract(payload_json, '$.operation_record.connection_id') = ?)",
                (OPERATION_RESERVED_EVENT, connection_id, connection_id),
            )
            for row in rows:
                fact = event_from_row(row)
                if (fact.source, fact.actor_id) != (OPERATION_EVENT_SOURCE, "local.node.operator"):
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
            return None if not identities else self._read(identities.pop())[0]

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

    def consume(self, *, scope, expected):
        with self._mutation(scope):
            current, operation = self._require_approval(expected)
            replacement = expected.transition(expected=expected, successor="consumed")
            self._require_live(scope, operation.record, expected)
            if self._start(operation.record, expected, scope) is not None:
                raise AuthorizationCeremonyConflict
            self._require_live(scope, operation.record, expected)
            self._append(APPROVAL_TRANSITIONED_EVENT, approval_event(expected, replacement))
            self._append(
                OPERATION_STAGED_EVENT,
                operation_staged_event(
                    operation,
                    successor="discovering",
                    commitment_digest=replacement.digest,
                ),
            )
            successor = current.lifecycle.begin(expected=current.lifecycle)
            self._append(_LIFECYCLE, self._lifecycle_event(current, operation, successor))
            return self._read(current.authorization_id)[0]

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
            # This journal prefix contains no admitted credential effects. The
            # reader rejects unknown effects/custody instead of inferring absence.
            # Recognized public reads retain their actual dispatch class on cleanup.
            interrupt_metadata_effects(self, current, current.lease.operation_id)
            approval = next(
                a
                for a in current.approvals
                if a.payload["operation_id"] == current.lease.operation_id
            )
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
        if type(expected) is not OAuthMetadataDiscoveryApproval:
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
        if operation.state.stage != "discovery_approval":
            raise AuthorizationCeremonyConflict
        return current, operation

    def _require_live(self, scope, operation, approval):
        self._unexpired(operation, approval)
        value = operation.payload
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
        self._unexpired(operation, approval)

    @staticmethod
    def _unexpired(operation, approval):
        now = time.time_ns() // 1_000_000
        if (
            not 0 < approval.payload["deadline_epoch_ms"] - now <= 120_000
            or now >= operation.payload["deadline_epoch_ms"]
        ):
            raise AuthorizationCeremonyConflict

    def _require_slot(self, operation, current):
        value = operation.payload
        # Current implementation admits initial authorization and an explicitly
        # cancelled predecessor. Existing credentials require the later custody path.
        state = ExternalAuthorizationState() if current is None else current.lifecycle
        lease = ExternalAuthorizationLease() if current is None else current.lease
        if (
            value["operation_kind"] != "authorize"
            or state.state != "absent"
            or (
                state.revision != value["expected_authorization_revision"]
                or lease.reserve(expected=lease, operation_id=value["operation_id"]).generation
                != value["lease_generation"]
            )
        ):
            raise AuthorizationCeremonyConflict
        self._require_single_identity(operation)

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
            if (fact.source, fact.actor_id) != (OPERATION_EVENT_SOURCE, "local.node.operator"):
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
        return tuple(event_from_row(row) for row in rows)

    def _read(self, authorization_id, *, repair=False):
        identity(authorization_id)
        facts = self._facts(authorization_id)
        if not facts:
            return None, ()
        operations, approvals, reservations, preparations, settlements = {}, {}, {}, {}, {}
        lifecycle, lease = ExternalAuthorizationState(), ExternalAuthorizationLease()
        effects = MetadataEffectReplay(self._db, self._graph)
        authorization_event = None
        for index, event in enumerate(facts):
            previous = None if index == 0 else facts[index - 1]
            if (event.source, event.actor_id) != (OPERATION_EVENT_SOURCE, "local.node.operator"):
                raise AuthorizationCeremonyUnavailable
            value = event.payload
            if value.get("authorization_id") != authorization_id:
                raise AuthorizationCeremonyUnavailable
            op_id = identity(value.get("operation_id"))
            if event.event_type in OPERATION_EVENTS:
                old = operations.get(op_id)
                new = replay_operation_event(old, event.event_type, value)
                if event.event_type == OPERATION_RESERVED_EVENT:
                    if self._reservation(op_id) != event:
                        raise AuthorizationCeremonyUnavailable
                    v = new.record.payload
                    if (
                        v["operation_kind"] != "authorize"
                        or lifecycle.state != "absent"
                        or (
                            v["expected_authorization_revision"] != lifecycle.revision
                            or v["predecessor_state"] != lifecycle.state
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                    lease = lease.reserve(expected=lease, operation_id=op_id)
                    if v["lease_generation"] != lease.generation:
                        raise AuthorizationCeremonyUnavailable
                    if authorization_event is None:
                        self._require_single_identity(new.record)
                        authorization_event = event
                    else:
                        initial = next(iter(operations.values())).record.payload
                        if any(
                            v[f] != initial[f]
                            for f in (
                                "connection_id",
                                "authorization_profile_id",
                                "authorization_profile_digest",
                            )
                        ):
                            raise AuthorizationCeremonyUnavailable
                    reservations[op_id] = event
                elif lease.operation_id != op_id or value["lease_generation"] != lease.generation:
                    raise AuthorizationCeremonyUnavailable
                elif event.event_type == OPERATION_STAGED_EVENT:
                    a = next(
                        (a for a in approvals.values() if a.payload["operation_id"] == op_id), None
                    )
                    expected = {"discovery_approval": "prepared", "discovering": "consumed"}.get(
                        new.state.stage
                    )
                    if (
                        a is None
                        or a.payload["state"] != expected
                        or a.digest != value["stage_commitment_digest"]
                        or previous is None
                        or previous.event_type != APPROVAL_TRANSITIONED_EVENT
                        or previous.sequence + 1 != event.sequence
                        or previous.payload["record_digest"] != a.digest
                    ):
                        raise AuthorizationCeremonyUnavailable
                else:
                    effects.require_settled(op_id)
                    a = next(
                        (a for a in approvals.values() if a.payload["operation_id"] == op_id), None
                    )
                    if (
                        a is None
                        or a.payload["state"]
                        not in ("consumed", "denied", "expired", "invalidated")
                        or (
                            value["settlement_evidence_digest"]
                            != self._absence_digest(old, a, value["diagnostic_code"])
                            or (
                                value["diagnostic_code"] == "denied"
                                and a.payload["state"] != "denied"
                            )
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                    lease = lease.settle(expected=lease, operation_id=op_id, outcome_unknown=False)
                    settlements[op_id] = event
                operations[op_id] = new
            elif event.event_type == APPROVAL_TRANSITIONED_EVENT:
                op = operations.get(op_id)
                if (
                    op is None
                    or lease.operation_id != op_id
                    or op.state.stage not in ("reserved", "discovery_approval", "discovering")
                ):
                    raise AuthorizationCeremonyUnavailable
                approval_id = identity(value.get("approval_id"))
                old = approvals.get(approval_id)
                new = replay_approval_event(old, event.event_type, value)
                self._join(op.record, new)
                if old is None:
                    if (
                        op.state.stage != "reserved"
                        or any(a.payload["operation_id"] == op_id for a in approvals.values())
                        or previous != reservations[op_id]
                        or previous.sequence + 1 != event.sequence
                    ):
                        raise AuthorizationCeremonyUnavailable
                    preparations[approval_id] = event
                elif op.state.stage != "discovery_approval":
                    raise AuthorizationCeremonyUnavailable
                approvals[approval_id] = new
            elif event.event_type in EFFECT_EVENT_FIELDS:
                effects.apply(
                    event,
                    operations.get(op_id),
                    next(
                        (a for a in approvals.values() if a.payload["operation_id"] == op_id), None
                    ),
                    lease,
                    lifecycle,
                )
            elif event.event_type == _LIFECYCLE:
                op = operations.get(op_id)
                if value.get("to_state") == "authorizing":
                    if (
                        lease.operation_id != op_id
                        or previous is None
                        or (
                            previous.event_type != OPERATION_STAGED_EVENT
                            or previous.sequence + 1 != event.sequence
                            or previous.payload["operation_id"] != op_id
                            or previous.payload["to_stage"] != "discovering"
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                else:
                    settled = settlements.get(op_id)
                    if (
                        lease.operation_id is not None
                        or settled is None
                        or (
                            settled.sequence + 1 != event.sequence
                            or settled.payload["diagnostic_code"] != value.get("diagnostic_code")
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                lifecycle = self._replay_lifecycle(lifecycle, op, value)
            else:
                # A future credential/custody/effect fact is never treated as absent.
                raise AuthorizationCeremonyUnavailable
        for op_id, op in operations.items():
            a = next((a for a in approvals.values() if a.payload["operation_id"] == op_id), None)
            if (
                a is None
                or op.state.stage == "reserved"
                or (op.state.stage == "discovery_approval" and a.payload["state"] == "consumed")
                or (
                    op.state.stage == "discovering"
                    and (a.payload["state"] != "consumed" or lifecycle.state != "authorizing")
                )
                or (
                    op.state.stage == "settled"
                    and a.payload["state"] not in ("consumed", "denied", "expired", "invalidated")
                )
            ):
                raise AuthorizationCeremonyUnavailable
            self._graph.operation(
                op.record, reservations[op_id], authorization_event, repair=repair
            )
        if (lease.operation_id is None and lifecycle.state != "absent") or (
            lease.operation_id is not None
            and operations[lease.operation_id].state.stage == "discovery_approval"
            and lifecycle.state != "absent"
        ):
            raise AuthorizationCeremonyUnavailable
        for a in approvals.values():
            self._graph.approval(a, preparations[a.payload["approval_id"]], repair=repair)
        return AuthorizationCeremonySnapshot(
            authorization_id,
            lifecycle,
            lease,
            tuple(operations.values()),
            tuple(approvals.values()),
            effects.finish(repair=repair),
        ), facts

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
    def _replay_lifecycle(current, operation, payload):
        v = record(bounded_value(payload, maximum_bytes=4096), _LIFECYCLE_FIELDS)
        if (
            operation is None
            or any(
                type(v[f]) is not int
                for f in ("schema_version", "revision", "expected_revision", "generation")
            )
            or (
                v["schema_version"] != 1
                or v["generation"] != 0
                or v["binding_digest"] is not None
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
        elif operation.state.stage == "settled" and operation.state.outcome == "no_effect":
            if v["to_state"] != operation.record.payload["predecessor_state"]:
                raise AuthorizationCeremonyUnavailable
            result = current.restore_no_effect(expected=current, predecessor=v["to_state"])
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
            "binding_digest": None,
            "generation": 0,
            "diagnostic_code": diagnostic_code,
        }

    def _append(self, kind, payload):
        return self._events.append(
            event_type=kind,
            source=OPERATION_EVENT_SOURCE,
            actor_id="local.node.operator",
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
