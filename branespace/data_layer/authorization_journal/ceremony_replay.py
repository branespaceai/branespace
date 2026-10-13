"""Replay authorization, approval, effect and custody facts as one canonical snapshot."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.data_layer.authorization_journal.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
    CustodyReplay,
)
from branespace.data_layer.authorization_journal.disconnect import (
    PROVEN,
    REQUEST_SCHEMA,
    REQUESTED,
    RETIRED,
    DisconnectReplay,
)
from branespace.data_layer.authorization_journal.metadata_effects import MetadataEffectReplay
from branespace.data_layer.authorization_journal.publications import (
    BINDING_PUBLISHED,
    CANDIDATE_VALIDATED,
    POINTER_PUBLISHED,
    PUBLICATION_EVENTS,
    QUARANTINE_SCHEMA_ID,
    CredentialPublicationReplay,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    EFFECT_OPERATION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    _operation_approval,
    operation_authority,
    replay_approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_DISPATCHED_EVENT,
    EFFECT_EVENT_FIELDS,
    EFFECT_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_EVENTS,
    OPERATION_RESERVED_EVENT,
    OPERATION_STAGED_EVENT,
    OAuthCallbackAdmission,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_AUTHORIZATION_RELATION,
    OAUTH_OPERATION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    value_digest,
)

from .ceremony_records import (
    _CONSUMED_STAGES,
    _LIFECYCLE,
    _REVIEW_STAGES,
    AuthorizationCeremonySnapshot,
)


@dataclass(frozen=True, slots=True)
class _FoldState:
    operations: dict
    approvals: dict
    reservations: dict
    preparations: dict
    settlements: dict
    approval_digests: dict
    callbacks: dict
    lifecycle: object
    lease: object
    authorization_event: object
    effects: tuple
    custody: tuple
    publications: tuple
    disconnects: tuple


def replay_ceremony(journal, authorization_id, *, repair=False, fold_factory=None, prefetch=None):
    identity(authorization_id)
    facts = journal._facts(authorization_id)
    if not facts:
        return None, ()
    operations, approvals, reservations, preparations, settlements = {}, {}, {}, {}, {}
    # Only the exact validated prefix may carry its private approval digests.
    approval_digests = {}
    callbacks = {}
    lifecycle, lease = ExternalAuthorizationState(), ExternalAuthorizationLease()
    graph = journal._graph.for_replay()
    effects = MetadataEffectReplay(journal, graph)
    custody = CustodyReplay(graph)
    publications = CredentialPublicationReplay(journal._require_refresh_grant)
    disconnects = DisconnectReplay(graph)
    authorization_event = None
    fold = None if fold_factory is None else fold_factory(journal, authorization_id)
    resumed = None if fold is None else fold.restore(journal, facts)
    start = 0
    if resumed is not None:
        start, saved = resumed
        operations, approvals = saved.operations, saved.approvals
        reservations, preparations = saved.reservations, saved.preparations
        settlements, approval_digests = saved.settlements, saved.approval_digests
        callbacks, lifecycle, lease = saved.callbacks, saved.lifecycle, saved.lease
        authorization_event = saved.authorization_event
        effects.effects, effects.reservations = saved.effects
        custody.items, custody.reservations = saved.custody
        (
            publications.validations,
            publications.quarantines,
            publications.binding,
            publications.pointer,
            publications._binding_event,
            publications.binding_revision,
            publications.pointer_revision,
            publications._pending_pointer_event,
        ) = saved.publications
        disconnects.items, disconnects.events = saved.disconnects
    for index in range(start, len(facts)):
        event = facts[index]
        previous = None if index == 0 else facts[index - 1]
        if event.event_type == REQUESTED:
            disconnects.request(event, lifecycle=lifecycle, operations=operations)
            continue
        operation_kind = (
            event.payload["operation_kind"]
            if event.event_type == OPERATION_RESERVED_EVENT
            else operations[event.payload["operation_id"]].state.kind
        )
        if (event.source, event.actor_id) != (
            OPERATION_EVENT_SOURCE,
            "ai.branespace.core.connections"
            if operation_kind == "refresh"
            else "local.node.operator",
        ):
            raise AuthorizationCeremonyUnavailable
        value = event.payload
        if value.get("authorization_id") != authorization_id:
            raise AuthorizationCeremonyUnavailable
        op_id = identity(value.get("operation_id"))
        if event.event_type in OPERATION_EVENTS:
            old = operations.get(op_id)
            new = replay_operation_event(old, event.event_type, value)
            if event.event_type == OPERATION_RESERVED_EVENT:
                if journal._reservation(op_id) != event:
                    raise AuthorizationCeremonyUnavailable
                v = new.record.payload
                if new.state.kind == "disconnect":
                    disconnects.require_operation(new.record)
                elif disconnects.active is not None:
                    raise AuthorizationCeremonyUnavailable
                lease = journal._reserve_lease(
                    new.record, lifecycle, lease, tuple(operations.values())
                )
                if v["lease_generation"] != lease.generation:
                    raise AuthorizationCeremonyUnavailable
                if authorization_event is None:
                    if fold is None:
                        journal._require_single_identity(new.record)
                    else:
                        fold.identity(journal, new.record)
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
                if new.state.kind in ("refresh", "disconnect"):
                    if (
                        new.state.stage
                        != ("refreshing" if new.state.kind == "refresh" else "disconnecting")
                        or previous != reservations[op_id]
                        or previous.sequence + 1 != event.sequence
                        or value["stage_commitment_digest"]
                        != new.record.payload["request_commitment_digest"]
                    ):
                        raise AuthorizationCeremonyUnavailable
                    operations[op_id] = new
                    continue
                a = _operation_approval(approvals.values(), op_id)
                if new.state.stage == "exchanging":
                    callback = OAuthCallbackAdmission(value["callback_record"])
                    browser = next(
                        (
                            e
                            for e in effects.effects.values()
                            if e.record.payload["operation_id"] == op_id and e.pending is not None
                        ),
                        None,
                    )
                    if browser is None or op_id in callbacks:
                        raise AuthorizationCeremonyUnavailable
                    journal._require_callback(
                        callback,
                        old,
                        a,
                        browser.pending,
                        tuple(effects.effects.values()),
                        tuple(custody.items.values()),
                    )
                    callbacks[op_id] = callback
                    operations[op_id] = new
                    continue
                expected = {
                    "discovery_approval": "prepared",
                    "discovering": "consumed",
                    "ceremony_approval": "prepared",
                    "pending_callback": "consumed",
                }.get(new.state.stage)
                if (
                    a is None
                    or a.payload["state"] != expected
                    or new.state.stage
                    != (_REVIEW_STAGES if expected == "prepared" else _CONSUMED_STAGES)[
                        a.payload["phase"]
                    ]
                    or a.digest != value["stage_commitment_digest"]
                    or previous is None
                    or previous.event_type != APPROVAL_TRANSITIONED_EVENT
                    or previous.sequence + 1 != event.sequence
                    or previous.payload["record_digest"] != a.digest
                ):
                    raise AuthorizationCeremonyUnavailable
            else:
                effects.require_settled(op_id)
                if new.state.kind == "disconnect":
                    disconnects.require_settlement(old, value, previous, event)
                    lease = lease.settle(expected=lease, operation_id=op_id, outcome_unknown=False)
                    settlements[op_id] = event
                    operations[op_id] = new
                    continue
                if new.state.outcome == "succeeded":
                    partial = AuthorizationCeremonySnapshot(
                        authorization_id,
                        lifecycle,
                        lease,
                        tuple(operations.values()),
                        tuple(approvals.values()),
                        tuple(effects.effects.values()),
                        tuple(custody.items.values()),
                        tuple(callbacks.values()),
                        tuple(publications.validations.values()),
                        publications.binding,
                        publications.pointer,
                    )
                    journal._require_published(partial, old)
                    if value["settlement_evidence_digest"] != value_digest(
                        POINTER_SCHEMA_ID, publications.pointer
                    ):
                        raise AuthorizationCeremonyUnavailable
                    lease = lease.settle(expected=lease, operation_id=op_id, outcome_unknown=False)
                    settlements[op_id] = event
                    operations[op_id] = new
                    continue
                if new.state.outcome in ("action_required", "outcome_unknown"):
                    q = publications.quarantines.get(op_id)
                    if (
                        q is None
                        or value["settlement_evidence_digest"]
                        != value_digest(QUARANTINE_SCHEMA_ID, q)
                        or q["outcome"] != new.state.outcome
                        or q["diagnostic_code"] != value["diagnostic_code"]
                        or not any(
                            c.record["operation_id"] == op_id
                            and c.record["bundle_kind"] == "credential"
                            and c.state.status == "quarantined"
                            for c in custody.items.values()
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                    lease = lease.settle(
                        expected=lease,
                        operation_id=op_id,
                        outcome_unknown=new.state.outcome == "outcome_unknown",
                    )
                    settlements[op_id] = event
                    operations[op_id] = new
                    continue
                if any(
                    e.record.payload["capability_name"]
                    in (
                        "connection.authorization.oauth.code.exchange",
                        "connection.authorization.oauth.token.refresh",
                    )
                    and e.record.payload["operation_id"] == op_id
                    and e.trace["dispatch_classification"] != "not_dispatched"
                    for e in effects.effects.values()
                ):
                    raise AuthorizationCeremonyUnavailable
                a = operation_authority(
                    approvals.values(),
                    old,
                    publications.binding,
                    _replay_approval_digests=approval_digests,
                )
                if (
                    a is None
                    or a.payload["state"] not in ("consumed", "denied", "expired", "invalidated")
                    or (
                        value["settlement_evidence_digest"]
                        != journal._absence_digest(old, a, value["diagnostic_code"])
                        or (value["diagnostic_code"] == "denied" and a.payload["state"] != "denied")
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
                if value["diagnostic_code"] == "authorization_failed" and (
                    op_id not in callbacks or callbacks[op_id].payload["response_kind"] != "error"
                ):
                    raise AuthorizationCeremonyUnavailable
                lease = lease.settle(
                    expected=lease,
                    operation_id=op_id,
                    outcome_unknown=old.record.payload["predecessor_state"] == "outcome_unknown",
                )
                settlements[op_id] = event
            operations[op_id] = new
        elif event.event_type == APPROVAL_TRANSITIONED_EVENT:
            op = operations.get(op_id)
            if (
                op is None
                or lease.operation_id != op_id
                or op.state.stage
                not in ("reserved", "discovery_approval", "discovering", "ceremony_approval")
            ):
                raise AuthorizationCeremonyUnavailable
            approval_id = identity(value.get("approval_id"))
            old = approvals.get(approval_id)
            new = replay_approval_event(old, event.event_type, value)
            journal._join(op.record, new)
            if old is None:
                if op.state.stage != (
                    "reserved" if new.payload["phase"] == "metadata_discovery" else "discovering"
                ) or any(
                    a.payload["operation_id"] == op_id
                    and a.payload["phase"] == new.payload["phase"]
                    for a in approvals.values()
                ):
                    raise AuthorizationCeremonyUnavailable
                if new.payload["phase"] == "metadata_discovery":
                    if previous != reservations[op_id] or previous.sequence + 1 != event.sequence:
                        raise AuthorizationCeremonyUnavailable
                else:
                    new.require_discovery(
                        operation=op,
                        discovery_approval=_operation_approval(
                            approvals.values(), op_id, "metadata_discovery"
                        ),
                        effects=tuple(effects.effects.values()),
                    )
                preparations[approval_id] = event
            elif op.state.stage != _REVIEW_STAGES[new.payload["phase"]]:
                raise AuthorizationCeremonyUnavailable
            approvals[approval_id] = new
            # replay_approval_event already proved this digest against new.payload.
            approval_digests[approval_id] = (new, value["record_digest"])
        elif event.event_type in EFFECT_EVENT_FIELDS:
            if disconnects.active is not None and event.event_type in (
                EFFECT_RESERVED_EVENT,
                EFFECT_DISPATCHED_EVENT,
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                event.event_type == EFFECT_RESERVED_EVENT
                and value["invocation_record"]["capability_name"]
                == "connection.authorization.oauth.code.exchange"
                and (op_id not in callbacks or callbacks[op_id].payload["response_kind"] != "code")
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                event.event_type == EFFECT_RESERVED_EVENT
                and value["invocation_record"]["capability_name"]
                == "connection.authorization.oauth.browser.launch"
                and (
                    previous is None
                    or previous.event_type != OPERATION_STAGED_EVENT
                    or previous.payload["to_stage"] != "pending_callback"
                    or previous.sequence + 1 != event.sequence
                    or value["pending_record"]["generation"]
                    != 1
                    + max(
                        (c.record["generation"] for c in custody.items.values()),
                        default=0,
                    )
                )
            ):
                raise AuthorizationCeremonyUnavailable
            effects.apply(
                event,
                operations.get(op_id),
                _operation_approval(approvals.values(), op_id, "metadata_discovery"),
                lease,
                lifecycle,
                operation_authority(
                    approvals.values(),
                    operations[op_id],
                    publications.binding,
                    _replay_approval_digests=approval_digests,
                ),
                binding=publications.binding,
                pointer=publications.pointer,
            )
        elif event.event_type in (CUSTODY_RESERVED, CUSTODY_OBSERVED):
            if disconnects.active is not None and event.event_type == CUSTODY_RESERVED:
                raise AuthorizationCeremonyUnavailable
            if (
                event.event_type == CUSTODY_OBSERVED
                and value["to_status"] == "superseded_unretired"
            ):
                publications.require_superseded_custody(value, tuple(custody.items.values()))
            if event.event_type == CUSTODY_OBSERVED and value["to_status"] == "current":
                publications.require_current_custody(value)
            if (
                event.event_type == CUSTODY_OBSERVED
                and value["to_status"] == "quarantined"
                and value["bundle_kind"] == "credential"
            ):
                publications.require_quarantined_custody(value)
            custody.apply(event, operations.get(op_id), lease, tuple(effects.effects.values()))
        elif event.event_type in (RETIRED, PROVEN):
            disconnects.apply(
                event,
                operation=operations.get(op_id),
                lease=lease,
                publications=publications,
                custody=tuple(custody.items.values()),
                previous=previous,
            )
        elif event.event_type in PUBLICATION_EVENTS:
            if disconnects.active is not None and event.event_type in (
                CANDIDATE_VALIDATED,
                BINDING_PUBLISHED,
                POINTER_PUBLISHED,
            ):
                raise AuthorizationCeremonyUnavailable
            publications.apply(
                event,
                operation=operations.get(op_id),
                approval=operation_authority(
                    approvals.values(),
                    operations[op_id],
                    publications.binding,
                    _replay_approval_digests=approval_digests,
                ),
                effects=tuple(effects.effects.values()),
                custody=tuple(custody.items.values()),
                lifecycle=lifecycle,
                lease=lease,
                previous=previous,
            )
        elif event.event_type == _LIFECYCLE:
            op = operations.get(op_id)
            if value.get("to_state") in ("authorizing", "refreshing"):
                if (
                    lease.operation_id != op_id
                    or previous is None
                    or (
                        previous.event_type != OPERATION_STAGED_EVENT
                        or previous.sequence + 1 != event.sequence
                        or previous.payload["operation_id"] != op_id
                        or previous.payload["to_stage"]
                        != ("refreshing" if value["to_state"] == "refreshing" else "discovering")
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
            else:
                settled = settlements.get(op_id)
                if (
                    (
                        lease.operation_id is not None
                        and not (
                            lease.unresolved
                            and lease.operation_id == op_id
                            and value.get("to_state") == "outcome_unknown"
                        )
                    )
                    or settled is None
                    or (
                        settled.sequence + 1 != event.sequence
                        or settled.payload["diagnostic_code"] != value.get("diagnostic_code")
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
            no_effect_target = None
            if op.state.kind == "refresh" and op.state.outcome == "no_effect":
                from .refresh import refresh_no_effect_target

                no_effect_target = refresh_no_effect_target(
                    publications.pointer,
                    tuple(publications.validations.values()),
                    settlements[op_id].created_at,
                )
            lifecycle = journal._replay_lifecycle(
                lifecycle,
                op,
                value,
                binding=publications.binding,
                no_effect_target=no_effect_target,
            )
        else:
            # A future credential/custody/effect fact is never treated as absent.
            raise AuthorizationCeremonyUnavailable
    checkpoint = None
    if fold is not None:
        checkpoint = fold.capture(
            _FoldState(
                operations,
                approvals,
                reservations,
                preparations,
                settlements,
                approval_digests,
                callbacks,
                lifecycle,
                lease,
                authorization_event,
                (effects.effects, effects.reservations),
                (custody.items, custody.reservations),
                (
                    publications.validations,
                    publications.quarantines,
                    publications.binding,
                    publications.pointer,
                    publications._binding_event,
                    publications.binding_revision,
                    publications.pointer_revision,
                    publications._pending_pointer_event,
                ),
                (disconnects.items, disconnects.events),
            ),
            len(facts),
        )
    if prefetch is not None:
        disconnect_ids = tuple(item.request["subject_id"] for item in disconnects.items.values())
        prefetch(
            graph,
            branes=(
                authorization_id,
                *operations,
                *(a.payload["approval_id"] for a in approvals.values()),
                *effects.effects,
                *custody.items,
                *disconnect_ids,
            ),
            relations=(
                (authorization_id, OAUTH_AUTHORIZATION_RELATION),
                *((key, OAUTH_OPERATION_RELATION) for key in operations),
                *((key, EFFECT_OPERATION_RELATION) for key in effects.effects),
                *((key, f"{REQUEST_SCHEMA}.authorization") for key in disconnect_ids),
            ),
            repair=repair,
        )
    for op_id, op in operations.items():
        if op.state.kind == "disconnect":
            d = disconnects.items.get(op_id)
            if (
                d is None
                or d.retirement is None
                or op.state.stage not in ("disconnecting", "settled")
            ):
                raise AuthorizationCeremonyUnavailable
            graph.operation(op.record, reservations[op_id], authorization_event, repair=repair)
            continue
        if op.state.kind == "refresh":
            if op.state.outcome == "no_effect" and any(
                c.record["operation_id"] == op_id and c.state.status != "proven_deleted"
                for c in custody.items.values()
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                op.state.stage not in ("refreshing", "settled")
                or not any(
                    e.record.payload["operation_id"] == op_id for e in effects.effects.values()
                )
                or not any(
                    c.record["operation_id"] == op_id and c.record["bundle_kind"] == "credential"
                    for c in custody.items.values()
                )
            ):
                raise AuthorizationCeremonyUnavailable
            graph.operation(op.record, reservations[op_id], authorization_event, repair=repair)
            continue
        a = _operation_approval(approvals.values(), op_id)
        if op_id in publications.quarantines and op.state.stage != "settled":
            raise AuthorizationCeremonyUnavailable
        if (
            a is None
            or op.state.stage == "reserved"
            or (op.state.stage in _REVIEW_STAGES.values() and a.payload["state"] == "consumed")
            or (
                op.state.stage in _CONSUMED_STAGES.values()
                and (a.payload["state"] != "consumed" or lifecycle.state != "authorizing")
            )
            or (
                op.state.stage == "pending_callback"
                and not any(
                    type(e.record) is OAuthCeremonyEffect
                    and e.record.kind == "browser_launch"
                    and e.record.payload["operation_id"] == op_id
                    for e in effects.effects.values()
                )
            )
            or (
                op.state.stage == "settled"
                and a.payload["state"] not in ("consumed", "denied", "expired", "invalidated")
            )
        ):
            raise AuthorizationCeremonyUnavailable
        if op.state.stage == "pending_callback" and not any(
            item.record["operation_id"] == op_id and item.record["bundle_kind"] == "pending"
            for item in custody.items.values()
        ):
            raise AuthorizationCeremonyUnavailable
        if (
            op.state.stage == "settled"
            and op.state.outcome == "no_effect"
            and any(
                item.record["operation_id"] == op_id and item.state.status != "proven_deleted"
                for item in custody.items.values()
            )
        ):
            raise AuthorizationCeremonyUnavailable
        for effect in effects.effects.values():
            if (
                effect.record.payload["operation_id"] == op_id
                and effect.pending is not None
                and effect.record.kind == "code_exchange"
                and not any(
                    c.record["operation_id"] == op_id and c.record["bundle_kind"] == "credential"
                    for c in custody.items.values()
                )
            ):
                raise AuthorizationCeremonyUnavailable
        graph.operation(op.record, reservations[op_id], authorization_event, repair=repair)
    if (
        lease.operation_id is None
        and lifecycle.state not in ("absent", "ready", "action_required", "disconnected", "revoked")
    ) or (
        lease.operation_id is not None
        and operations[lease.operation_id].state.stage == "discovery_approval"
        and lifecycle.state != operations[lease.operation_id].record.payload["predecessor_state"]
    ):
        raise AuthorizationCeremonyUnavailable
    for a in approvals.values():
        graph.approval(a, preparations[a.payload["approval_id"]], repair=repair)
    validations, binding, pointer = publications.finish(tuple(custody.items.values()))
    if (
        disconnects.active is not None
        and disconnects.active.retirement is not None
        and any(
            item.state.status not in ("deletion_pending", "proven_deleted")
            for item in custody.items.values()
        )
    ):
        raise AuthorizationCeremonyUnavailable
    snapshot = AuthorizationCeremonySnapshot(
        authorization_id,
        lifecycle,
        lease,
        tuple(operations.values()),
        tuple(approvals.values()),
        effects.finish(repair=repair),
        custody.finish(repair=repair),
        tuple(callbacks.values()),
        validations,
        binding,
        pointer,
        tuple(publications.quarantines.values()),
        publications.binding_revision,
        publications.pointer_revision,
        disconnects.finish(repair=repair),
    )
    if fold is not None:
        fold.publish(checkpoint)
    return snapshot, facts
