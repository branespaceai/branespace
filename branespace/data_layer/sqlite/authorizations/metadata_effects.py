"""Dedicated metadata effect journal beside the owning authorization writer."""

from __future__ import annotations

import time

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._effect_events import (
    EFFECT_RESERVED_EVENT,
    EFFECT_TRACED_EVENT,
    OAuthMetadataEffectSnapshot,
    effect_event,
    replay_effect_event,
    trace_record,
    validate_trace,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._issuer_candidates import (
    OAuthAuthorizationServerCandidates,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._metadata_effects import (
    OAuthMetadataEffect,
)


class AuthorizationMetadataEffectConflict(ValueError):
    def __init__(self):
        super().__init__("authorization_metadata_effect_conflict")


class MetadataEffectReplay:
    """Rebuild only facts in the exact parent operation/approval prefix."""

    def __init__(self, database, graph):
        self._db, self._graph = database, graph
        self.effects, self.reservations = {}, {}

    def apply(self, event, operation, approval, lease, lifecycle):
        v = event.payload
        if (
            operation is None
            or approval is None
            or lifecycle.state != "authorizing"
            or lease.unresolved
            or lease.operation_id != v["operation_id"]
            or lease.generation != v["lease_generation"]
        ):
            raise AuthorizationMetadataEffectConflict
        effect_id = v.get("effect_id")
        old = self.effects.get(effect_id)
        new = replay_effect_event(old, event.event_type, v)
        new.record.require_parents(operation, approval)
        if event.event_type == EFFECT_RESERVED_EVENT:
            rows = self._db.execute(
                "SELECT id FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.effect_id') = ? LIMIT 2",
                (EFFECT_RESERVED_EVENT, effect_id),
            ).fetchall()
            if len(rows) != 1 or rows[0]["id"] != event.id:
                raise AuthorizationMetadataEffectConflict
            require_unused_role(tuple(self.effects.values()), new.record)
            require_candidate_parents(
                tuple(self.effects.values()), new.record, new.candidates, operation, approval
            )
            self.reservations[effect_id] = event
        self.effects[effect_id] = new

    def require_settled(self, operation_id):
        if any(
            e.record.payload["operation_id"] == operation_id and e.state.stage != "traced"
            for e in self.effects.values()
        ):
            raise AuthorizationMetadataEffectConflict

    def finish(self, *, repair):
        for effect_id, effect in self.effects.items():
            self._graph.effect(effect.record, self.reservations[effect_id], repair=repair)
        return tuple(self.effects.values())


def require_unused_role(effects, invocation):
    v, scope = invocation.payload, invocation.payload["authority_scope"]
    previous = tuple(e for e in effects if e.record.payload["operation_id"] == v["operation_id"])
    if (
        any(e.record.payload["effect_id"] == v["effect_id"] for e in effects)
        or any(
            e.record.payload["authority_scope"]["metadata_role"] == scope["metadata_role"]
            for e in previous
        )
        or len(previous) != scope["read_number"] - 1
        or (
            scope["read_number"] == 2
            and (
                previous[0].state.stage != "traced"
                or previous[0].trace["terminal_state"] != "succeeded"
            )
        )
    ):
        raise AuthorizationMetadataEffectConflict


def require_candidate_parents(effects, invocation, candidates, operation, approval):
    if invocation.payload["authority_scope"]["metadata_role"] == "protected_resource":
        if candidates is not None:
            raise AuthorizationMetadataEffectConflict
        return
    if type(candidates) is not OAuthAuthorizationServerCandidates:
        raise AuthorizationMetadataEffectConflict
    first = tuple(
        e
        for e in effects
        if e.record.payload["operation_id"] == invocation.payload["operation_id"]
        and e.record.payload["authority_scope"]["metadata_role"] == "protected_resource"
    )
    if (
        len(first) != 1
        or first[0].state.stage != "traced"
        or first[0].trace["terminal_state"] != "succeeded"
    ):
        raise AuthorizationMetadataEffectConflict
    candidates.require_invocation(invocation)
    candidates.require_parents(
        operation=operation, approval=approval, first_effect=first[0].record, trace=first[0].trace
    )


class SQLiteAuthorizationMetadataEffectStore:
    """Requires trusted live admission and validated-result participants.

    Participants run within the same writer as the parent journal. The store
    never executes a provider and cannot infer transport success from a digest.
    """

    def __init__(self, ceremonies, *, require_effect_current, require_result):
        if not callable(require_effect_current) or not callable(require_result):
            raise AuthorizationMetadataEffectConflict
        self._journal, self._current, self._result = (
            ceremonies,
            require_effect_current,
            require_result,
        )

    def get(self, *, authorization_id, effect_id):
        current = self._journal.get_authorization(authorization_id)
        return (
            None
            if current is None
            else next(
                (e for e in current.effects if e.record.payload["effect_id"] == effect_id), None
            )
        )

    def reserve(self, *, scope, invocation, candidates=None):
        j = self._journal
        with j._mutation(scope):
            if type(invocation) is not OAuthMetadataEffect:
                raise AuthorizationMetadataEffectConflict
            current, operation, approval = self._parents(invocation)
            require_unused_role(current.effects, invocation)
            require_candidate_parents(current.effects, invocation, candidates, operation, approval)
            self._admit(scope, current, operation, approval, invocation)
            kind, value = effect_event(invocation, candidates=candidates)
            j._append(kind, value)
            result = j._read(invocation.payload["authorization_id"], repair=True)[0]
            return next(e for e in result.effects if e.record == invocation)

    def dispatch(self, *, scope, expected):
        j = self._journal
        with j._mutation(scope):
            if (
                type(expected) is not OAuthMetadataEffectSnapshot
                or expected.state.stage != "reserved"
            ):
                raise AuthorizationMetadataEffectConflict
            current, operation, approval = self._parents(expected.record)
            if expected not in current.effects:
                raise AuthorizationMetadataEffectConflict
            self._admit(scope, current, operation, approval, expected.record)
            kind, value = effect_event(expected.record, expected)
            j._append(kind, value)
            result = j._read(expected.record.payload["authorization_id"])[0]
            return next(e for e in result.effects if e.record == expected.record)

    def trace(self, *, scope, expected, trace):
        j = self._journal
        with j._mutation(scope):
            if type(expected) is not OAuthMetadataEffectSnapshot:
                raise AuthorizationMetadataEffectConflict
            current = j._read(expected.record.payload["authorization_id"])[0]
            actual = (
                None
                if current is None
                else next((e for e in current.effects if e.record == expected.record), None)
            )
            trace = validate_trace(
                expected.record, expected.state if actual is None else actual.state, trace
            )
            if actual is not None and actual.state.stage == "traced" and actual.trace == trace:
                return actual  # Historical result only, no live admission or provider call.
            if actual != expected:
                raise AuthorizationMetadataEffectConflict
            kind, value = effect_event(expected.record, expected, trace=trace)
            if kind != EFFECT_TRACED_EVENT:
                raise AuthorizationMetadataEffectConflict
            if trace["terminal_state"] == "succeeded":
                current, operation, approval = self._parents(expected.record)
                self._admit(scope, current, operation, approval, expected.record)
                if self._result(expected.record, trace, scope) is not None:
                    raise AuthorizationMetadataEffectConflict
                self._admit(scope, current, operation, approval, expected.record)
            j._append(kind, value)
            result = j._read(expected.record.payload["authorization_id"])[0]
            return next(e for e in result.effects if e.record == expected.record)

    def _parents(self, invocation):
        current = self._journal._read(invocation.payload["authorization_id"])[0]
        if current is None:
            raise AuthorizationMetadataEffectConflict
        operation = next(
            (
                o
                for o in current.operations
                if o.record.payload["operation_id"] == invocation.payload["operation_id"]
            ),
            None,
        )
        approval = next(
            (
                a
                for a in current.approvals
                if a.payload["approval_id"] == invocation.payload["authority_scope"]["approval_id"]
            ),
            None,
        )
        invocation.require_parents(operation, approval)
        if (
            current.lifecycle.state != "authorizing"
            or current.lease.unresolved
            or current.lease.operation_id != invocation.payload["operation_id"]
            or current.lease.generation != invocation.payload["lease_generation"]
        ):
            raise AuthorizationMetadataEffectConflict
        return current, operation, approval

    def _admit(self, scope, current, operation, approval, invocation):
        j = self._journal
        j._require_live(scope, operation.record, approval)
        self._unexpired(invocation)
        if self._current(invocation, operation, approval, current.lease, scope) is not None:
            raise AuthorizationMetadataEffectConflict
        j._require_live(scope, operation.record, approval)
        self._unexpired(invocation)

    @staticmethod
    def _unexpired(invocation):
        if not 0 < invocation.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000 <= 60000:
            raise AuthorizationMetadataEffectConflict


def interrupt_metadata_effects(journal, current, operation_id):
    """Local cleanup preserves markers; it never calls a transport or a provider."""
    for effect in current.effects:
        if effect.record.payload["operation_id"] == operation_id and effect.state.stage != "traced":
            kind, value = effect_event(
                effect.record, effect, trace=trace_record(effect, diagnostic_code="interrupted")
            )
            journal._append(kind, value)
