"""Canonical inventory metadata. This adapter never opens a vault or handles its values."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid5

from branespace.kernel.domain.external_authorizations.effects import ExternalCustodyState
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.custody_events import (
    CUSTODY_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    digest,
    identity,
    record,
)

CUSTODY_RESERVED = "kernel.connection_authorization.oauth.custody.reserved"
CUSTODY_OBSERVED = "kernel.connection_authorization.oauth.custody.observed"
_BASE = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "authorization_id",
        "operation_id",
        "generation",
        "bundle_kind",
        "bundle_revision",
        "lease_generation",
    )
)
_OBSERVED = _BASE | {"from_status", "to_status", "evidence_digest"}
_COORDINATES = ("authorization_id", "generation", "bundle_kind", "bundle_revision")


class AuthorizationCustodyConflict(ValueError):
    def __init__(self):
        super().__init__("authorization_custody_conflict")


def custody_id(authorization_id, generation, kind, revision):
    return str(uuid5(UUID(authorization_id), f"{CUSTODY_SCHEMA_ID}:{generation}:{kind}:{revision}"))


@dataclass(frozen=True, slots=True)
class AuthorizationCustodySnapshot:
    record: object
    state: ExternalCustodyState


class CustodyReplay:
    def __init__(self, graph):
        self._graph = graph
        self.items, self.reservations = {}, {}

    def apply(self, event, operation, lease, effects):
        v = record(
            bounded_value(event.payload, maximum_bytes=8192),
            _BASE if event.event_type == CUSTODY_RESERVED else _OBSERVED,
        )
        for k in ("subject_id", "authorization_id", "operation_id"):
            identity(v[k])
        for k in ("revision", "generation", "bundle_revision", "lease_generation"):
            if type(v[k]) is not int or not 1 <= v[k] < 2**63:
                raise AuthorizationCustodyConflict
        if (
            type(v["schema_version"]) is not int
            or v["schema_version"] != 1
            or type(v["expected_revision"]) is not int
            or type(v["bundle_kind"]) is not str
            or v["bundle_kind"] not in ("pending", "credential")
            or operation is None
            or operation.state.stage == "settled"
            or lease.unresolved
            or (lease.operation_id, lease.generation) != (v["operation_id"], v["lease_generation"])
            or v["authorization_id"] != operation.record.payload["authorization_id"]
            or v["subject_id"] != custody_id(*(v[k] for k in _COORDINATES))
        ):
            raise AuthorizationCustodyConflict
        old = self.items.get(v["subject_id"])
        if event.event_type == CUSTODY_RESERVED:
            if old is not None or (v["revision"], v["expected_revision"]) != (1, 0):
                raise AuthorizationCustodyConflict
            if v["bundle_kind"] == "pending":
                matching = tuple(
                    e
                    for e in effects
                    if e.pending is not None
                    and e.record.payload["operation_id"] == v["operation_id"]
                    and e.record.kind == "browser_launch"
                )
                if len(matching) != 1 or any(
                    v[k] != matching[0].pending.payload[k]
                    for k in ("generation", "bundle_revision")
                ):
                    raise AuthorizationCustodyConflict
            else:
                matching = tuple(
                    e
                    for e in effects
                    if (
                        e.record.payload["capability_name"]
                        in (
                            "connection.authorization.oauth.code.exchange",
                            "connection.authorization.oauth.token.refresh",
                        )
                    )
                    and e.record.payload["operation_id"] == v["operation_id"]
                )
                if (
                    len(matching) != 1
                    or matching[0].state.stage != "reserved"
                    or operation.state.stage not in ("exchanging", "refreshing")
                    or (
                        operation.state.kind != "refresh"
                        and any(
                            v[k] != matching[0].pending.payload[k]
                            for k in ("generation", "bundle_revision")
                        )
                    )
                    or (
                        operation.state.kind == "refresh"
                        and (
                            v["generation"]
                            != matching[0].record.payload["authority_scope"]["generation"]
                            or v["bundle_revision"] != operation.record.payload["lease_generation"]
                        )
                    )
                ):
                    raise AuthorizationCustodyConflict
            self.items[v["subject_id"]] = AuthorizationCustodySnapshot(
                bounded_value(v), ExternalCustodyState()
            )
            self.reservations[v["subject_id"]] = event
        elif event.event_type == CUSTODY_OBSERVED:
            if (
                old is None
                or any(v[k] != old.record[k] for k in _COORDINATES)
                or (
                    v["expected_revision"] != old.state.revision
                    or v["revision"] != old.state.revision + 1
                    or v["from_status"] != old.state.status
                    or (
                        old.record["bundle_kind"] == "pending"
                        and v["to_status"] in ("current", "superseded_unretired")
                    )
                )
            ):
                raise AuthorizationCustodyConflict
            if (
                v["to_status"] in ("deletion_pending", "proven_deleted")
                and any(
                    e.record.payload["operation_id"] == v["operation_id"]
                    and e.pending is not None
                    and e.record.kind == "code_exchange"
                    and e.state.dispatched
                    for e in effects
                )
                and not any(
                    item.record["operation_id"] == v["operation_id"]
                    and item.record["bundle_kind"] == "credential"
                    and item.state.status == "current"
                    for item in self.items.values()
                )
            ):
                raise AuthorizationCustodyConflict
            digest(v["evidence_digest"])
            self.items[v["subject_id"]] = AuthorizationCustodySnapshot(
                old.record, old.state.observe(expected=old.state, successor=v["to_status"])
            )
        else:
            raise AuthorizationCustodyConflict

    def finish(self, *, repair):
        for key in self.items:
            self._graph._brane(key, CUSTODY_SCHEMA_ID, self.reservations[key], repair)
        return tuple(self.items.values())


def reserve_pending_event(operation, pending):
    return reserve_bundle_event(operation, pending, kind="pending")


def reserve_bundle_event(operation, pending, *, kind):
    if kind not in ("pending", "credential"):
        raise AuthorizationCustodyConflict
    p, o = pending.payload, operation.record.payload
    return {
        "schema_version": 1,
        "subject_id": custody_id(
            o["authorization_id"], p["generation"], kind, p["bundle_revision"]
        ),
        "revision": 1,
        "expected_revision": 0,
        **{k: o[k] for k in ("authorization_id", "operation_id", "lease_generation")},
        "generation": p["generation"],
        "bundle_kind": kind,
        "bundle_revision": p["bundle_revision"],
    }


def observe_custody(
    journal, *, scope, expected, successor, operation_id, evidence_digest, require_evidence
):
    projection = _check_observation(
        journal, scope, expected, successor, evidence_digest, require_evidence
    )
    with journal._mutation(scope):
        selection, payload, _ = _prepare_observation(
            journal, scope, expected, successor, operation_id, evidence_digest, require_evidence
        )
        journal._append(CUSTODY_OBSERVED, payload)
        return next(
            item
            for item in projection.current(**selection).custody
            if item.record == expected.record
        )


def _check_observation(journal, scope, expected, successor, evidence_digest, require_evidence):
    from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
        current_projection,
    )

    projection = current_projection(journal)
    if type(expected) is not AuthorizationCustodySnapshot or not projection.accepts_evidence(
        require_evidence, "custody"
    ):
        raise AuthorizationCustodyConflict
    if not callable(require_evidence):
        # A custody snapshot has opaque record/state fields. The closed branch
        # must establish owner-canonical identity before even inspecting them.
        projection.run_custody_evidence(
            scope, require_evidence, expected, successor, evidence_digest
        )
    return projection


def _prepare_observation(
    journal, scope, expected, successor, operation_id, evidence_digest, require_evidence
):
    from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
        current_projection,
    )

    projection = current_projection(journal)
    selection = {
        "authorization_id": expected.record["authorization_id"],
        "operation_id": operation_id,
        "custody_id": expected.record["subject_id"],
    }
    current = projection.current(**selection)
    if (
        current is None
        or expected not in current.custody
        or current.lease.operation_id != operation_id
        or current.lease.unresolved
    ):
        raise AuthorizationCustodyConflict
    replacement = expected.state.observe(expected=expected.state, successor=successor)
    digest(evidence_digest)
    if (
        projection.run_custody_evidence(
            scope, require_evidence, expected, successor, evidence_digest
        )
        is not None
    ):
        raise AuthorizationCustodyConflict
    payload = {
        **expected.record,
        "operation_id": operation_id,
        "lease_generation": current.lease.generation,
        "revision": replacement.revision,
        "expected_revision": expected.state.revision,
        "from_status": expected.state.status,
        "to_status": successor,
        "evidence_digest": evidence_digest,
    }
    return selection, payload, AuthorizationCustodySnapshot(expected.record, replacement)
