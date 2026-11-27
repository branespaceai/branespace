"""Dedicated metadata effect journal beside the owning authorization writer."""

from __future__ import annotations

import time

from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
    current_projection,
    source_command,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_RESERVED,
    reserve_bundle_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    OAuthMetadataEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
    EFFECT_TRACED_EVENT,
    OAuthMetadataEffectSnapshot,
    effect_event,
    replay_effect_event,
    trace_record,
    validate_trace,
)


class AuthorizationMetadataEffectConflict(ValueError):
    def __init__(self):
        super().__init__("authorization_metadata_effect_conflict")


class MetadataEffectReplay:
    """Rebuild only facts in the exact parent operation/approval prefix."""

    def __init__(self, journal, graph):
        self._journal, self._graph = journal, graph
        self.effects, self.reservations = {}, {}

    def apply(
        self,
        event,
        operation,
        approval,
        lease,
        lifecycle,
        ceremony_approval=None,
        *,
        binding=None,
        pointer=None,
    ):
        v = event.payload
        refresh = operation is not None and operation.state.kind == "refresh"
        if (
            operation is None
            or (approval is None and not refresh)
            or lifecycle.state != ("refreshing" if refresh else "authorizing")
            or lease.unresolved
            or lease.operation_id != v["operation_id"]
            or lease.generation != v["lease_generation"]
        ):
            raise AuthorizationMetadataEffectConflict
        effect_id = v.get("effect_id")
        old = self.effects.get(effect_id)
        new = replay_effect_event(old, event.event_type, v)
        if refresh:
            if type(new.record) is not OAuthRefreshEffect:
                raise AuthorizationMetadataEffectConflict
            new.record.require_parents(
                operation=operation, approval=ceremony_approval, binding=binding, pointer=pointer
            )
            if (
                event.event_type != EFFECT_TRACED_EVENT
                or new.trace["terminal_state"] == "succeeded"
            ):
                self._journal._require_refresh_grant(
                    authority=new.record.payload["authority_scope"],
                    revision=new.record.payload["grant_event_revision"],
                    before_sequence=event.sequence,
                )
        elif type(new.record) is OAuthCeremonyEffect:
            new.record.require_parents(operation, ceremony_approval, new.pending)
        else:
            new.record.require_parents(operation, approval)
        if event.event_type == EFFECT_RESERVED_EVENT:
            reservations = self._journal._effect_reservation_ids(effect_id)
            if reservations != (event.id,):
                raise AuthorizationMetadataEffectConflict
            if refresh:
                if any(
                    e.record.payload["operation_id"] == v["operation_id"]
                    for e in self.effects.values()
                ):
                    raise AuthorizationMetadataEffectConflict
            elif type(new.record) is OAuthCeremonyEffect:
                require_ceremony_predecessors(tuple(self.effects.values()), new)
            else:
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


def require_ceremony_predecessors(effects, current):
    previous = tuple(
        e
        for e in effects
        if e.record.payload["operation_id"] == current.record.payload["operation_id"]
    )
    expected = 2 if current.record.kind == "browser_launch" else 3
    if (
        len(previous) != expected
        or any(
            e.state.stage != "traced" or e.trace["terminal_state"] != "succeeded" for e in previous
        )
        or (expected == 2 and any(type(e.record) is not OAuthMetadataEffect for e in previous))
        or (
            expected == 3
            and (
                type(previous[-1].record) is not OAuthCeremonyEffect
                or previous[-1].record.kind != "browser_launch"
                or previous[-1].pending != current.pending
            )
        )
        or current.pending.payload["bundle_revision"] != current.record.payload["lease_generation"]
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


class AuthorizationMetadataEffectStore:
    """Requires trusted live admission and validated-result participants.

    Participants run within the same writer as the parent journal. The store
    never executes a provider and cannot infer transport success from a digest.
    """

    def __init__(self, ceremonies, *, require_effect_current, require_result):
        if not callable(require_effect_current) or not current_projection(
            ceremonies
        ).accepts_evidence(require_result, "result"):
            raise AuthorizationMetadataEffectConflict
        self._journal, self._current, self._result = (
            ceremonies,
            require_effect_current,
            require_result,
        )

    def get(self, *, authorization_id, effect_id):
        current = current_projection(self._journal).current(
            authorization_id=authorization_id, effect_id=effect_id
        )
        return (
            None
            if current is None
            else next(
                (e for e in current.effects if e.record.payload["effect_id"] == effect_id), None
            )
        )

    @source_command
    def reserve(self, *, scope, invocation, candidates=None, pending=None):
        j = self._journal
        with j._mutation(scope):
            ceremony = type(invocation) is OAuthCeremonyEffect
            if type(invocation) is not OAuthMetadataEffect and not ceremony:
                raise AuthorizationMetadataEffectConflict
            current, operation, approval = self._parents(invocation, pending=pending)
            if ceremony:
                if invocation.kind != "code_exchange" or candidates is not None:
                    raise AuthorizationMetadataEffectConflict
                probe = replay_effect_event(
                    None, EFFECT_RESERVED_EVENT, effect_event(invocation, pending=pending)[1]
                )
                require_ceremony_predecessors(current.effects, probe)
            else:
                if pending is not None:
                    raise AuthorizationMetadataEffectConflict
                require_unused_role(current.effects, invocation)
                require_candidate_parents(
                    current.effects, invocation, candidates, operation, approval
                )
            self._admit(scope, current, operation, approval, invocation)
            kind, value = effect_event(invocation, candidates=candidates, pending=pending)
            j._append(kind, value)
            if ceremony:
                j._append(
                    CUSTODY_RESERVED, reserve_bundle_event(operation, pending, kind="credential")
                )
            result = j.get_current_operation(invocation.payload["operation_id"])
            return next(e for e in result.effects if e.record == invocation)

    @source_command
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
            result = j.get_current_operation(expected.record.payload["operation_id"])
            return next(e for e in result.effects if e.record == expected.record)

    @source_command
    def require_current(self, *, scope, expected):
        """Admit the exact persisted effect and its live parents in the caller's writer."""
        with self._journal._mutation(scope):
            if type(expected) is not OAuthMetadataEffectSnapshot:
                raise AuthorizationMetadataEffectConflict
            current, operation, approval = self._parents(expected.record)
            if expected not in current.effects:
                raise AuthorizationMetadataEffectConflict
            self._admit(scope, current, operation, approval, expected.record)

    def inspect_current(self, *, expected):
        """Observe exact effect custody without claiming a writer or admitting an effect.

        The caller owns a read snapshot and checks its current runtime/source
        parents there. Dispatch still uses require_current/dispatch in a writer.
        No admission callback runs on this observation path.
        """
        with current_projection(self._journal).effect_inspection_boundary():
            if type(expected) is not OAuthMetadataEffectSnapshot:
                raise AuthorizationMetadataEffectConflict
            current, operation, approval = self._parents(expected.record)
            if expected not in current.effects or current.disconnect_requested:
                raise AuthorizationMetadataEffectConflict
            self._journal._unexpired(operation.record, approval)
            self._unexpired(expected.record)
            self._journal.require_current_connection(operation.record)
            return current, operation, approval

    @source_command
    def trace(self, *, scope, expected, trace):
        j = self._journal
        with j._mutation(scope):
            if type(expected) is not OAuthMetadataEffectSnapshot:
                raise AuthorizationMetadataEffectConflict
            current = j.get_current_operation(expected.record.payload["operation_id"])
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
                if (
                    current_projection(self._journal).run_result_evidence(
                        scope, self._result, expected.record, trace
                    )
                    is not None
                ):
                    raise AuthorizationMetadataEffectConflict
                self._admit(scope, current, operation, approval, expected.record)
            j._append(kind, value)
            result = j.get_current_operation(expected.record.payload["operation_id"])
            return next(e for e in result.effects if e.record == expected.record)

    def _parents(self, invocation, *, pending=None):
        current = self._journal.get_current_operation(invocation.payload["operation_id"])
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
        if type(invocation) is OAuthRefreshEffect:
            from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
                require_refresh_effect,
            )
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
                operation_authority,
            )

            approval = operation_authority(current.approvals, operation, current.binding)
            require_refresh_effect(self._journal, invocation, current, operation, approval)
            return current, operation, approval
        approval = next(
            (
                a
                for a in current.approvals
                if a.payload["approval_id"] == invocation.payload["authority_scope"]["approval_id"]
            ),
            None,
        )
        if type(invocation) is OAuthCeremonyEffect:
            found = next((e for e in current.effects if e.record == invocation), None)
            if found is None and pending is None:
                raise AuthorizationMetadataEffectConflict
            if pending is None:
                pending = found.pending
            elif found is not None:
                raise AuthorizationMetadataEffectConflict
            invocation.require_parents(operation, approval, pending)
            entries = tuple(
                item
                for item in current.custody
                if item.record["bundle_kind"] == "pending"
                and item.record["generation"] == pending.payload["generation"]
                and item.record["bundle_revision"] == pending.payload["bundle_revision"]
            )
            if len(entries) != 1 or entries[0].state.status != "written":
                raise AuthorizationMetadataEffectConflict
            if found is not None and invocation.kind == "code_exchange":
                candidates = tuple(
                    item
                    for item in current.custody
                    if item.record["operation_id"] == invocation.payload["operation_id"]
                    and item.record["bundle_kind"] == "credential"
                )
                if len(candidates) != 1 or candidates[0].state.status not in (
                    "reserved",
                    "written",
                ):
                    raise AuthorizationMetadataEffectConflict
        else:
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
        if (
            self._journal._run_callback(
                scope, self._current, invocation, operation, approval, current.lease, scope
            )
            is not None
        ):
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
