"""Shared single-event ceremony transitions over explicit parent state."""

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    PROVEN,
    REQUESTED,
    RETIRED,
    DisconnectReplay,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    MetadataEffectReplay,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _CONSUMED_STAGES,
    _LIFECYCLE,
    _REVIEW_STAGES,
    AuthorizationCeremonySnapshot,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
    CustodyReplay,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    BINDING_PUBLISHED,
    CANDIDATE_VALIDATED,
    POINTER_PUBLISHED,
    PUBLICATION_EVENTS,
    QUARANTINE_RECORDED,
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
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
    value_digest,
)


@dataclass(frozen=True, slots=True)
class CeremonyFoldState:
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
    previous_event: object = None
    initial_operation_id: str | None = None
    latest_operation_id: str | None = None
    maximum_generation: int = 0
    maximum_generation_event: object = None
    current_custody_id: str | None = None
    binding_operation_id: str | None = None
    lifecycle_event: object = None
    lifecycle_binding_event: object = None
    binding_event: object = None
    pointer_event: object = None
    operation_events: dict = field(default_factory=dict)
    approval_events: dict = field(default_factory=dict)
    effect_events: dict = field(default_factory=dict)
    custody_events: dict = field(default_factory=dict)
    validation_events: dict = field(default_factory=dict)
    quarantine_events: dict = field(default_factory=dict)
    disconnect_events: dict = field(default_factory=dict)
    callback_events: dict = field(default_factory=dict)
    disconnect_retirements: dict = field(default_factory=dict)
    disconnect_lifecycle_events: dict = field(default_factory=dict)
    operation_prior_pointer_events: dict = field(default_factory=dict)


class _Inputs:
    """The only four acquisition seams; online owners supply loaded witnesses.

    Audit may supply journal readers. Pure protocol rules are separate so an
    online loader does not need a journal, session or database handle.
    """

    _PURE = frozenset(
        (
            "_reserve_lease",
            "_require_callback",
            "_join",
            "_absence_digest",
            "_require_published",
            "_replay_lifecycle",
        )
    )
    _DEPENDENCIES = frozenset(
        (
            "_reservation",
            "_require_single_identity",
            "_effect_reservation_ids",
            "_require_refresh_grant",
        )
    )

    def __init__(self, rules, dependencies):
        self.rules, self.dependencies = rules, dependencies

    def __getattr__(self, name):
        if name in self._PURE:
            return getattr(self.rules, name)
        if name in self._DEPENDENCIES:
            return getattr(self.dependencies, name)
        raise AttributeError(name)


class CeremonyReducer:
    """One shared event reducer for bounded online facts and complete audit.

    State is private to an admitted writer/snapshot; it is not a serialized
    authorization history. Online dependencies must validate already acquired
    exact witnesses, with no storage callbacks. Audit explicitly supplies its
    historical readers. Valid internal prefixes are retained until finish.
    A failed apply invalidates this reducer; discard it when rolling back.
    """

    def __init__(
        self,
        authorization_id,
        *,
        rules,
        dependencies,
        graph=None,
        state=None,
        operation_replay=replay_operation_event,
        approval_replay=replay_approval_event,
        authority=operation_authority,
    ):
        identity(authorization_id)
        self.authorization_id = authorization_id
        self._inputs = _Inputs(rules, dependencies)
        self._operation_replay, self._approval_replay = operation_replay, approval_replay
        self._operation_authority = authority
        self.graph = graph
        self.effects = MetadataEffectReplay(self._inputs, graph)
        self.custody = CustodyReplay(graph)
        self.publications = CredentialPublicationReplay(
            lambda **kwargs: self._inputs._require_refresh_grant(**kwargs)
        )
        self.disconnects = DisconnectReplay(graph)
        if state is None:
            state = CeremonyFoldState(
                {},
                {},
                {},
                {},
                {},
                {},
                {},
                ExternalAuthorizationState(),
                ExternalAuthorizationLease(),
                None,
                ({}, {}),
                ({}, {}),
                ({}, {}, None, None, None, 0, 0, None),
                ({}, {}),
            )
        for name in CeremonyFoldState.__dataclass_fields__:
            if name not in ("effects", "custody", "publications", "disconnects"):
                value = getattr(state, name)
                setattr(self, name, dict(value) if isinstance(value, dict) else value)
        self.effects.effects, self.effects.reservations = (dict(value) for value in state.effects)
        self.custody.items, self.custody.reservations = (dict(value) for value in state.custody)
        (
            self.publications.validations,
            self.publications.quarantines,
            self.publications.binding,
            self.publications.pointer,
            self.publications._binding_event,
            self.publications.binding_revision,
            self.publications.pointer_revision,
            self.publications._pending_pointer_event,
        ) = (dict(value) if isinstance(value, dict) else value for value in state.publications)
        self.disconnects.items, self.disconnects.events = (
            dict(value) for value in state.disconnects
        )

    @property
    def last_event(self):
        return self.previous_event

    def use_dependencies(self, dependencies):
        """Replace only the explicitly acquired witnesses for the next event."""
        self._inputs.dependencies = dependencies

    def state(self):
        """Copy record containers and exact event references for delta storage.

        Protocol records are replaced, never mutated by this reducer. Container
        copies preserve a before-state while subsequent events update the writer.
        """
        values = {
            name: dict(value) if isinstance(value, dict) else value
            for name in CeremonyFoldState.__dataclass_fields__
            if name not in ("effects", "custody", "publications", "disconnects")
            for value in (getattr(self, name),)
        }
        return CeremonyFoldState(
            **values,
            effects=(dict(self.effects.effects), dict(self.effects.reservations)),
            custody=(dict(self.custody.items), dict(self.custody.reservations)),
            publications=(
                dict(self.publications.validations),
                dict(self.publications.quarantines),
                self.publications.binding,
                self.publications.pointer,
                self.publications._binding_event,
                self.publications.binding_revision,
                self.publications.pointer_revision,
                self.publications._pending_pointer_event,
            ),
            disconnects=(dict(self.disconnects.items), dict(self.disconnects.events)),
        )

    def apply(self, event):
        self._apply(event)
        value, kind = event.payload, event.event_type
        op_id = value["operation_id"]
        if kind in OPERATION_EVENTS:
            self.operation_events[op_id] = event
            if kind == OPERATION_RESERVED_EVENT:
                self.initial_operation_id = self.initial_operation_id or op_id
                self.latest_operation_id = op_id
                if self.operations[op_id].state.kind == "refresh":
                    if self.pointer_event is None:
                        raise AuthorizationCeremonyUnavailable
                    self.operation_prior_pointer_events[op_id] = self.pointer_event
            elif kind == OPERATION_STAGED_EVENT and value["to_stage"] == "exchanging":
                self.callback_events[op_id] = event
        elif kind == APPROVAL_TRANSITIONED_EVENT:
            self.approval_events[value["approval_id"]] = event
        elif kind in EFFECT_EVENT_FIELDS:
            self.effect_events[value["effect_id"]] = event
        elif kind in (CUSTODY_RESERVED, CUSTODY_OBSERVED):
            custody_id = value["subject_id"]
            self.custody_events[custody_id] = event
            if kind == CUSTODY_RESERVED and value["generation"] > self.maximum_generation:
                self.maximum_generation_event = event
            self.maximum_generation = max(self.maximum_generation, value["generation"])
            if self.custody.items[custody_id].state.status == "current":
                self.current_custody_id = custody_id
            elif self.current_custody_id == custody_id:
                self.current_custody_id = None
        elif kind == CANDIDATE_VALIDATED:
            self.validation_events[op_id] = event
        elif kind == BINDING_PUBLISHED:
            self.binding_event, self.binding_operation_id = event, op_id
        elif kind == POINTER_PUBLISHED:
            self.pointer_event = event
        elif kind == QUARANTINE_RECORDED:
            self.quarantine_events[op_id] = event
        elif kind in (REQUESTED, RETIRED, PROVEN):
            self.disconnect_events[op_id] = event
            if kind == REQUESTED:
                self.disconnect_lifecycle_events[op_id] = self.lifecycle_event
            if kind == RETIRED:
                self.binding_event = self.pointer_event = event
                self.binding_operation_id = None
                self.disconnect_retirements[op_id] = event
        elif kind == _LIFECYCLE:
            self.lifecycle_event = event
            self.lifecycle_binding_event = (
                self.binding_event if self.publications.binding is not None else None
            )
        self.previous_event = event

    def _apply(self, event):
        previous = self.previous_event
        if event.payload.get("authorization_id") != self.authorization_id:
            raise AuthorizationCeremonyUnavailable
        if event.event_type == REQUESTED:
            self.disconnects.request(event, lifecycle=self.lifecycle, operations=self.operations)
            return
        operation_kind = (
            event.payload["operation_kind"]
            if event.event_type == OPERATION_RESERVED_EVENT
            else self.operations[event.payload["operation_id"]].state.kind
        )
        if (event.source, event.actor_id) != (
            OPERATION_EVENT_SOURCE,
            "ai.branespace.core.connections"
            if operation_kind == "refresh"
            else "local.node.operator",
        ):
            raise AuthorizationCeremonyUnavailable
        value = event.payload
        if value.get("authorization_id") != self.authorization_id:
            raise AuthorizationCeremonyUnavailable
        op_id = identity(value.get("operation_id"))
        if event.event_type in OPERATION_EVENTS:
            old = self.operations.get(op_id)
            new = self._operation_replay(old, event.event_type, value)
            if event.event_type == OPERATION_RESERVED_EVENT:
                if self._inputs._reservation(op_id) != event:
                    raise AuthorizationCeremonyUnavailable
                v = new.record.payload
                if new.state.kind == "disconnect":
                    self.disconnects.require_operation(new.record)
                elif self.disconnects.active is not None:
                    raise AuthorizationCeremonyUnavailable
                self.lease = self._inputs._reserve_lease(
                    new.record, self.lifecycle, self.lease, tuple(self.operations.values())
                )
                if v["lease_generation"] != self.lease.generation:
                    raise AuthorizationCeremonyUnavailable
                if self.authorization_event is None:
                    self._inputs._require_single_identity(new.record)
                    self.authorization_event = event
                else:
                    initial = self.authorization_event.payload["operation_record"]
                    if any(
                        v[f] != initial[f]
                        for f in (
                            "connection_id",
                            "authorization_profile_id",
                            "authorization_profile_digest",
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                self.reservations[op_id] = event
            elif (
                self.lease.operation_id != op_id
                or value["lease_generation"] != self.lease.generation
            ):
                raise AuthorizationCeremonyUnavailable
            elif event.event_type == OPERATION_STAGED_EVENT:
                if new.state.kind in ("refresh", "disconnect"):
                    if (
                        new.state.stage
                        != ("refreshing" if new.state.kind == "refresh" else "disconnecting")
                        or previous != self.reservations[op_id]
                        or previous.sequence + 1 != event.sequence
                        or value["stage_commitment_digest"]
                        != new.record.payload["request_commitment_digest"]
                    ):
                        raise AuthorizationCeremonyUnavailable
                    self.operations[op_id] = new
                    return
                a = _operation_approval(self.approvals.values(), op_id)
                if new.state.stage == "exchanging":
                    callback = OAuthCallbackAdmission(value["callback_record"])
                    browser = next(
                        (
                            e
                            for e in self.effects.effects.values()
                            if e.record.payload["operation_id"] == op_id and e.pending is not None
                        ),
                        None,
                    )
                    if browser is None or op_id in self.callbacks:
                        raise AuthorizationCeremonyUnavailable
                    self._inputs._require_callback(
                        callback,
                        old,
                        a,
                        browser.pending,
                        tuple(self.effects.effects.values()),
                        tuple(self.custody.items.values()),
                    )
                    self.callbacks[op_id] = callback
                    self.operations[op_id] = new
                    return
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
                self.effects.require_settled(op_id)
                if new.state.kind == "disconnect":
                    self.disconnects.require_settlement(old, value, previous, event)
                    self.lease = self.lease.settle(
                        expected=self.lease, operation_id=op_id, outcome_unknown=False
                    )
                    self.settlements[op_id] = event
                    self.operations[op_id] = new
                    return
                if new.state.outcome == "succeeded":
                    partial = AuthorizationCeremonySnapshot(
                        self.authorization_id,
                        self.lifecycle,
                        self.lease,
                        tuple(self.operations.values()),
                        tuple(self.approvals.values()),
                        tuple(self.effects.effects.values()),
                        tuple(self.custody.items.values()),
                        tuple(self.callbacks.values()),
                        tuple(self.publications.validations.values()),
                        self.publications.binding,
                        self.publications.pointer,
                    )
                    self._inputs._require_published(partial, old)
                    if value["settlement_evidence_digest"] != value_digest(
                        POINTER_SCHEMA_ID, self.publications.pointer
                    ):
                        raise AuthorizationCeremonyUnavailable
                    self.lease = self.lease.settle(
                        expected=self.lease, operation_id=op_id, outcome_unknown=False
                    )
                    self.settlements[op_id] = event
                    self.operations[op_id] = new
                    return
                if new.state.outcome in ("action_required", "outcome_unknown"):
                    q = self.publications.quarantines.get(op_id)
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
                            for c in self.custody.items.values()
                        )
                    ):
                        raise AuthorizationCeremonyUnavailable
                    self.lease = self.lease.settle(
                        expected=self.lease,
                        operation_id=op_id,
                        outcome_unknown=new.state.outcome == "outcome_unknown",
                    )
                    self.settlements[op_id] = event
                    self.operations[op_id] = new
                    return
                if any(
                    e.record.payload["capability_name"]
                    in (
                        "connection.authorization.oauth.code.exchange",
                        "connection.authorization.oauth.token.refresh",
                    )
                    and e.record.payload["operation_id"] == op_id
                    and e.trace["dispatch_classification"] != "not_dispatched"
                    for e in self.effects.effects.values()
                ):
                    raise AuthorizationCeremonyUnavailable
                a = self._operation_authority(
                    self.approvals.values(),
                    old,
                    self.publications.binding,
                    _replay_approval_digests=self.approval_digests,
                )
                if (
                    a is None
                    or a.payload["state"] not in ("consumed", "denied", "expired", "invalidated")
                    or (
                        value["settlement_evidence_digest"]
                        != self._inputs._absence_digest(old, a, value["diagnostic_code"])
                        or (value["diagnostic_code"] == "denied" and a.payload["state"] != "denied")
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
                if value["diagnostic_code"] == "authorization_failed" and (
                    op_id not in self.callbacks
                    or self.callbacks[op_id].payload["response_kind"] != "error"
                ):
                    raise AuthorizationCeremonyUnavailable
                self.lease = self.lease.settle(
                    expected=self.lease,
                    operation_id=op_id,
                    outcome_unknown=old.record.payload["predecessor_state"] == "outcome_unknown",
                )
                self.settlements[op_id] = event
            self.operations[op_id] = new
        elif event.event_type == APPROVAL_TRANSITIONED_EVENT:
            op = self.operations.get(op_id)
            if (
                op is None
                or self.lease.operation_id != op_id
                or op.state.stage
                not in ("reserved", "discovery_approval", "discovering", "ceremony_approval")
            ):
                raise AuthorizationCeremonyUnavailable
            approval_id = identity(value.get("approval_id"))
            old = self.approvals.get(approval_id)
            new = self._approval_replay(old, event.event_type, value)
            self._inputs._join(op.record, new)
            if old is None:
                if op.state.stage != (
                    "reserved" if new.payload["phase"] == "metadata_discovery" else "discovering"
                ) or any(
                    a.payload["operation_id"] == op_id
                    and a.payload["phase"] == new.payload["phase"]
                    for a in self.approvals.values()
                ):
                    raise AuthorizationCeremonyUnavailable
                if new.payload["phase"] == "metadata_discovery":
                    if (
                        previous != self.reservations[op_id]
                        or previous.sequence + 1 != event.sequence
                    ):
                        raise AuthorizationCeremonyUnavailable
                else:
                    new.require_discovery(
                        operation=op,
                        discovery_approval=_operation_approval(
                            self.approvals.values(), op_id, "metadata_discovery"
                        ),
                        effects=tuple(self.effects.effects.values()),
                    )
                self.preparations[approval_id] = event
            elif op.state.stage != _REVIEW_STAGES[new.payload["phase"]]:
                raise AuthorizationCeremonyUnavailable
            self.approvals[approval_id] = new
            # replay_approval_event already proved this digest against new.payload.
            self.approval_digests[approval_id] = (new, value["record_digest"])
        elif event.event_type in EFFECT_EVENT_FIELDS:
            if self.disconnects.active is not None and event.event_type in (
                EFFECT_RESERVED_EVENT,
                EFFECT_DISPATCHED_EVENT,
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                event.event_type == EFFECT_RESERVED_EVENT
                and value["invocation_record"]["capability_name"]
                == "connection.authorization.oauth.code.exchange"
                and (
                    op_id not in self.callbacks
                    or self.callbacks[op_id].payload["response_kind"] != "code"
                )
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
                    or value["pending_record"]["generation"] != 1 + self.maximum_generation
                )
            ):
                raise AuthorizationCeremonyUnavailable
            self.effects.apply(
                event,
                self.operations.get(op_id),
                _operation_approval(self.approvals.values(), op_id, "metadata_discovery"),
                self.lease,
                self.lifecycle,
                self._operation_authority(
                    self.approvals.values(),
                    self.operations[op_id],
                    self.publications.binding,
                    _replay_approval_digests=self.approval_digests,
                ),
                binding=self.publications.binding,
                pointer=self.publications.pointer,
            )
        elif event.event_type in (CUSTODY_RESERVED, CUSTODY_OBSERVED):
            if self.disconnects.active is not None and event.event_type == CUSTODY_RESERVED:
                raise AuthorizationCeremonyUnavailable
            if (
                event.event_type == CUSTODY_OBSERVED
                and value["to_status"] == "superseded_unretired"
            ):
                self.publications.require_superseded_custody(
                    value, tuple(self.custody.items.values())
                )
            if event.event_type == CUSTODY_OBSERVED and value["to_status"] == "current":
                self.publications.require_current_custody(value)
            if (
                event.event_type == CUSTODY_OBSERVED
                and value["to_status"] == "quarantined"
                and value["bundle_kind"] == "credential"
            ):
                self.publications.require_quarantined_custody(value)
            self.custody.apply(
                event, self.operations.get(op_id), self.lease, tuple(self.effects.effects.values())
            )
        elif event.event_type in (RETIRED, PROVEN):
            self.disconnects.apply(
                event,
                operation=self.operations.get(op_id),
                lease=self.lease,
                publications=self.publications,
                custody=tuple(self.custody.items.values()),
                previous=previous,
            )
        elif event.event_type in PUBLICATION_EVENTS:
            if self.disconnects.active is not None and event.event_type in (
                CANDIDATE_VALIDATED,
                BINDING_PUBLISHED,
                POINTER_PUBLISHED,
            ):
                raise AuthorizationCeremonyUnavailable
            self.publications.apply(
                event,
                operation=self.operations.get(op_id),
                approval=self._operation_authority(
                    self.approvals.values(),
                    self.operations[op_id],
                    self.publications.binding,
                    _replay_approval_digests=self.approval_digests,
                ),
                effects=tuple(self.effects.effects.values()),
                custody=tuple(self.custody.items.values()),
                lifecycle=self.lifecycle,
                lease=self.lease,
                previous=previous,
            )
        elif event.event_type == _LIFECYCLE:
            op = self.operations.get(op_id)
            if value.get("to_state") in ("authorizing", "refreshing"):
                if (
                    self.lease.operation_id != op_id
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
                settled = self.settlements.get(op_id)
                if (
                    (
                        self.lease.operation_id is not None
                        and not (
                            self.lease.unresolved
                            and self.lease.operation_id == op_id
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
                from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
                    refresh_no_effect_target,
                )

                no_effect_target = refresh_no_effect_target(
                    self.publications.pointer,
                    tuple(self.publications.validations.values()),
                    self.settlements[op_id].created_at,
                )
            self.lifecycle = self._inputs._replay_lifecycle(
                self.lifecycle,
                op,
                value,
                binding=self.publications.binding,
                no_effect_target=no_effect_target,
            )
        else:
            # A future credential/custody/effect fact is never treated as absent.
            raise AuthorizationCeremonyUnavailable

    def finish(self, *, repair=False):
        for op_id, op in self.operations.items():
            if op.state.kind == "disconnect":
                d = self.disconnects.items.get(op_id)
                if (
                    d is None
                    or d.retirement is None
                    or op.state.stage not in ("disconnecting", "settled")
                ):
                    raise AuthorizationCeremonyUnavailable
                if self.graph is not None:
                    self.graph.operation(
                        op.record, self.reservations[op_id], self.authorization_event, repair=repair
                    )
                continue
            if op.state.kind == "refresh":
                if op.state.outcome == "no_effect" and any(
                    c.record["operation_id"] == op_id and c.state.status != "proven_deleted"
                    for c in self.custody.items.values()
                ):
                    raise AuthorizationCeremonyUnavailable
                if (
                    op.state.stage not in ("refreshing", "settled")
                    or not any(
                        e.record.payload["operation_id"] == op_id
                        for e in self.effects.effects.values()
                    )
                    or not any(
                        c.record["operation_id"] == op_id
                        and c.record["bundle_kind"] == "credential"
                        for c in self.custody.items.values()
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
                if self.graph is not None:
                    self.graph.operation(
                        op.record, self.reservations[op_id], self.authorization_event, repair=repair
                    )
                continue
            a = _operation_approval(self.approvals.values(), op_id)
            if op_id in self.publications.quarantines and op.state.stage != "settled":
                raise AuthorizationCeremonyUnavailable
            if (
                a is None
                or op.state.stage == "reserved"
                or (op.state.stage in _REVIEW_STAGES.values() and a.payload["state"] == "consumed")
                or (
                    op.state.stage in _CONSUMED_STAGES.values()
                    and (a.payload["state"] != "consumed" or self.lifecycle.state != "authorizing")
                )
                or (
                    op.state.stage == "pending_callback"
                    and not any(
                        type(e.record) is OAuthCeremonyEffect
                        and e.record.kind == "browser_launch"
                        and e.record.payload["operation_id"] == op_id
                        for e in self.effects.effects.values()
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
                for item in self.custody.items.values()
            ):
                raise AuthorizationCeremonyUnavailable
            if (
                op.state.stage == "settled"
                and op.state.outcome == "no_effect"
                and any(
                    item.record["operation_id"] == op_id and item.state.status != "proven_deleted"
                    for item in self.custody.items.values()
                )
            ):
                raise AuthorizationCeremonyUnavailable
            for effect in self.effects.effects.values():
                if (
                    effect.record.payload["operation_id"] == op_id
                    and effect.pending is not None
                    and effect.record.kind == "code_exchange"
                    and not any(
                        c.record["operation_id"] == op_id
                        and c.record["bundle_kind"] == "credential"
                        for c in self.custody.items.values()
                    )
                ):
                    raise AuthorizationCeremonyUnavailable
            if self.graph is not None:
                self.graph.operation(
                    op.record, self.reservations[op_id], self.authorization_event, repair=repair
                )
        if (
            self.lease.operation_id is None
            and self.lifecycle.state
            not in ("absent", "ready", "action_required", "disconnected", "revoked")
        ) or (
            self.lease.operation_id is not None
            and self.operations[self.lease.operation_id].state.stage == "discovery_approval"
            and self.lifecycle.state
            != self.operations[self.lease.operation_id].record.payload["predecessor_state"]
        ):
            raise AuthorizationCeremonyUnavailable
        if self.graph is not None:
            for a in self.approvals.values():
                self.graph.approval(a, self.preparations[a.payload["approval_id"]], repair=repair)
        validations, binding, pointer = self.publications.finish(tuple(self.custody.items.values()))
        if (
            self.disconnects.active is not None
            and self.disconnects.active.retirement is not None
            and any(
                item.state.status not in ("deletion_pending", "proven_deleted")
                for item in self.custody.items.values()
            )
        ):
            raise AuthorizationCeremonyUnavailable
        snapshot = AuthorizationCeremonySnapshot(
            self.authorization_id,
            self.lifecycle,
            self.lease,
            tuple(self.operations.values()),
            tuple(self.approvals.values()),
            self.effects.finish(repair=repair)
            if self.graph is not None
            else tuple(self.effects.effects.values()),
            self.custody.finish(repair=repair)
            if self.graph is not None
            else tuple(self.custody.items.values()),
            tuple(self.callbacks.values()),
            validations,
            binding,
            pointer,
            tuple(self.publications.quarantines.values()),
            self.publications.binding_revision,
            self.publications.pointer_revision,
            self.disconnects.finish(repair=repair)
            if self.graph is not None
            else tuple(self.disconnects.items.values()),
        )
        return snapshot
