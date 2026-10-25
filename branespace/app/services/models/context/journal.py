"""Selected-database compaction journal and atomic derived-generation publication.

All identifiers use the existing brane/event/relation substrate. Bodies use its
transactional structured-content store. This module never opens a database by
path, issues SQL, or changes a source message.
"""

from dataclasses import asdict, replace

from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionPhase, CompactionProgress
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONTEXT_EVENT_SOURCE,
    CONTEXT_GENERATION_BRANE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_INPUT_RECORDED,
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_OPERATION_STATUS,
    CONTEXT_SUMMARY_BRANE,
    CONTEXT_UNIT_RECORDED,
    CONVERSATION_CONTEXT_OPERATION,
    GENERATION_UNIT,
    OPERATION_CONTEXT_GENERATION,
    SUMMARY_CONTENT,
    SUMMARY_CONTENT_SCHEMA,
    SUMMARY_COVERAGE,
    SUMMARY_INPUT,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService

_TERMINAL = {"completed", "failed", "cancelled", "interrupted", "outcome_unknown"}


def _registry(session):
    return BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )


def _require_owned(session, resource_id, principal, brane_type=None):
    session.ownership.require_private_scope(principal)
    if session.ownership.get_owned(resource_id, principal) is None:
        raise ResourceAuthorityError("Context resource is unavailable.")
    brane = session.branes.get_brane(resource_id)
    if brane is None:
        raise ResourceAuthorityError("Context resource is unavailable.")
    require_brane_fact(
        brane,
        session.events.get_event(brane.source_event_id),
        brane_type=brane_type or brane.brane_type,
    )
    return brane


def _append(session, kind, actor, payload):
    if kind == CONTEXT_OPERATION_STATUS:
        # Revision is the canonical event sequence, projected after append.
        payload = {
            key: value for key, value in payload.items() if value is not None and key != "revision"
        }
    return session.events.append(
        event_type=kind, actor_id=actor, source=CONTEXT_EVENT_SOURCE, payload=payload
    )


def _link(session, scope, kind, actor, *participants):
    return _registry(session).create_relation_in_current_transaction(
        scope=scope,
        relation_type=kind,
        actor_id=actor,
        participants=tuple(
            RelationParticipant(role, target_type, identity, index)
            for index, (role, target_type, identity) in enumerate(participants, 1)
        ),
    )


def _brane(session, scope, principal, kind, actor):
    registry = _registry(session)
    value = registry.create_brane_in_current_transaction(
        scope=scope, brane_type=kind, actor_id=actor
    )
    record_resource_ownership(
        registry=registry,
        ownership=session.ownership,
        transaction_scope=scope,
        principal_scope=principal,
        resource_id=value.id,
        actor_id=actor,
    )
    return value.id


def _status(session, operation_id):
    events = session.events.list_events_by_type(
        event_types=(CONTEXT_OPERATION_STATUS,), operation_id=operation_id
    )
    if not events:
        return None
    previous = None
    for event in events:
        if event.source != CONTEXT_EVENT_SOURCE or event.payload["operation_id"] != operation_id:
            raise ContextBudgetError("context operation status evidence invalid")
        progress = CompactionProgress(**dict(event.payload))
        if previous is not None and previous.phase.value in _TERMINAL:
            raise ContextBudgetError("context operation has competing terminal facts")
        previous = replace(progress, revision=event.sequence)
    return previous


class ContextJournal:
    def __init__(
        self,
        *,
        storage_provider,
        principal,
        conversation_id,
        operation_id,
        actor_id,
        require_current,
    ):
        self.provider, self.principal, self.conversation_id = (
            storage_provider,
            principal,
            conversation_id,
        )
        self.operation_id, self.actor_id, self._current = operation_id, actor_id, require_current

    @classmethod
    def begin(
        cls,
        *,
        storage_provider,
        principal,
        conversation_id,
        actor_id,
        require_current,
        model_target,
        compaction_provider_id,
        profile_revision,
        turn_id=None,
        process_generation,
        compaction_revision=None,
        routing_attempt_id=None,
    ):
        require_current()
        if (turn_id is None) == (routing_attempt_id is None):
            raise ContextBudgetError("exact context parent required")
        with storage_provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            _require_owned(session, conversation_id, principal, "core.conversation")
            operation_id = _brane(session, scope, principal, CONTEXT_OPERATION_BRANE, actor_id)
            _link(
                session,
                scope,
                CONVERSATION_CONTEXT_OPERATION,
                actor_id,
                ("conversation", "brane", conversation_id),
                ("operation", "brane", operation_id),
            )
            _append(
                session,
                CONTEXT_OPERATION_STARTED,
                actor_id,
                {
                    "operation_id": operation_id,
                    "conversation_id": conversation_id,
                    "turn_id": turn_id,
                    "parent_operation_id": turn_id or routing_attempt_id,
                    "routing_attempt_id": routing_attempt_id,
                    "model_target": asdict(model_target),
                    "compaction_provider_id": compaction_provider_id,
                    "profile_revision": profile_revision,
                    "process_generation": process_generation,
                    "compaction_revision": compaction_revision,
                },
            )
        return cls(
            storage_provider=storage_provider,
            principal=principal,
            conversation_id=conversation_id,
            operation_id=operation_id,
            actor_id=actor_id,
            require_current=require_current,
        )

    def record_progress(self, progress):
        if type(progress) is not CompactionProgress or progress.operation_id != self.operation_id:
            raise ContextBudgetError("context progress identity mismatch")
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            self._require_owned(session)
            previous = _status(session, self.operation_id)
            if previous is not None and previous.phase.value in _TERMINAL:
                if replace(previous, revision=None) == replace(progress, revision=None):
                    return previous
                raise ContextBudgetError("context operation is already terminal")
            if progress.phase is CompactionPhase.COMPLETED:
                raise ContextBudgetError("completion requires atomic generation publication")
            if (
                previous is not None
                and previous.phase is CompactionPhase.COMPACTING
                and progress.phase is CompactionPhase.MEASURING
            ):
                raise ContextBudgetError("context operation cannot move backwards")
            event = _append(session, CONTEXT_OPERATION_STATUS, self.actor_id, asdict(progress))
        return replace(progress, revision=event.sequence)

    def read_status(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self._require_owned(session)
            return _status(session, self.operation_id)

    def _require_owned(self, session):
        _require_owned(session, self.conversation_id, self.principal, "core.conversation")
        _require_owned(session, self.operation_id, self.principal, CONTEXT_OPERATION_BRANE)
        relation = session.relations.find_relation_by_type_and_participants(
            relation_type=CONVERSATION_CONTEXT_OPERATION,
            participants=(
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, self.conversation_id, 1
                ),
                RelationParticipant("operation", RelationTargetType.BRANE, self.operation_id, 2),
            ),
        )
        if relation is None:
            raise ResourceAuthorityError("Context operation is unavailable.")
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=CONVERSATION_CONTEXT_OPERATION,
            participants=relation.participants,
        )

    def publish(
        self,
        units,
        derivations,
        measurement,
        *,
        budget,
        validate_source,
        require_authority,
        summary_sources=None,
        omitted_sources=(),
    ):
        """Publish all summaries, ordered lineage, generation and completion atomically.

        validate_source checks original source revision/ownership in this writer.
        summary_sources maps already-published summary handles to their branes;
        a new summary's actual inputs remain distinct from transitive coverage.
        """
        self._current()
        from .readback import require_summary_unit

        summaries = dict(summary_sources or {})
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            require_authority(session, scope=scope)
            self._require_owned(session)
            previous = _status(session, self.operation_id)
            if previous is None or previous.phase.value in _TERMINAL:
                raise ContextBudgetError("context operation cannot publish")
            for derived in derivations:
                summary = derived.summary
                for source in summary.sources:
                    validate_source(session, scope, source)
                summary_id = _brane(
                    session, scope, self.principal, CONTEXT_SUMMARY_BRANE, self.actor_id
                )
                stored = session.structured_content.publish(
                    brane_id=summary_id,
                    schema_id=SUMMARY_CONTENT_SCHEMA,
                    content=native_request_bytes({"text": summary.materialized_text}),
                    scope=scope,
                )
                _link(
                    session,
                    scope,
                    SUMMARY_CONTENT,
                    self.actor_id,
                    ("summary", "brane", summary_id),
                    ("content", "object", str(stored.object_id)),
                )
                for index, item in enumerate(derived.inputs):
                    if item.role == "summary":
                        parent = summaries.get(item.handle)
                        if parent is None:
                            raise ContextBudgetError("summary parent unavailable")
                        require_summary_unit(session, self, parent, item)
                        self._input(session, scope, summary_id, item, index, parent)
                    else:
                        self._input(session, scope, summary_id, item, index, None)
                for index, source in enumerate(summary.sources):
                    evidence = _append(
                        session,
                        CONTEXT_COVERAGE_RECORDED,
                        self.actor_id,
                        {
                            "operation_id": self.operation_id,
                            "summary_id": summary_id,
                            "position": index,
                            **asdict(source),
                        },
                    )
                    _link(
                        session,
                        scope,
                        SUMMARY_COVERAGE,
                        self.actor_id,
                        ("summary", "brane", summary_id),
                        ("source", "brane", source.source_id),
                        ("coverage", "event", evidence.id),
                    )
                summaries[summary.handle] = summary_id
            generation_id = _brane(
                session, scope, self.principal, CONTEXT_GENERATION_BRANE, self.actor_id
            )
            for position, source in enumerate(omitted_sources):
                _append(
                    session,
                    "kernel.context.source.omitted",
                    self.actor_id,
                    {
                        "operation_id": self.operation_id,
                        "generation_id": generation_id,
                        "position": position,
                        "reason": "recent_history_strategy",
                        **asdict(source),
                    },
                )
            for index, item in enumerate(units):
                for source in item.sources:
                    validate_source(session, scope, source)
                parent = summaries.get(item.handle) if item.role == "summary" else None
                if item.role == "summary" and parent is None:
                    raise ContextBudgetError("generation summary unavailable")
                if parent is not None:
                    require_summary_unit(session, self, parent, item)
                for source_index, source in enumerate(item.sources):
                    evidence = _append(
                        session,
                        CONTEXT_UNIT_RECORDED,
                        self.actor_id,
                        {
                            "operation_id": self.operation_id,
                            "generation_id": generation_id,
                            "position": index,
                            "source_position": source_index,
                            "handle": item.handle,
                            "role": item.role,
                            "compactable": item.compactable,
                            "splittable": item.splittable,
                            "content_digest": item.content_digest,
                            "summary_id": parent,
                            **asdict(source),
                        },
                    )
                    _link(
                        session,
                        scope,
                        GENERATION_UNIT,
                        self.actor_id,
                        ("generation", "brane", generation_id),
                        ("unit", "brane", parent or source.source_id),
                        ("position", "event", evidence.id),
                    )
            _link(
                session,
                scope,
                OPERATION_CONTEXT_GENERATION,
                self.actor_id,
                ("operation", "brane", self.operation_id),
                ("generation", "brane", generation_id),
            )
            _append(
                session,
                CONTEXT_GENERATION_PUBLISHED,
                self.actor_id,
                {
                    "operation_id": self.operation_id,
                    "generation_id": generation_id,
                    "request_digest": measurement.request_digest,
                    "input_tokens": measurement.input_tokens,
                    "count_kind": measurement.kind.value,
                    "budget_commitment": budget.commitment,
                    "unit_count": len(units),
                    "summary_count": len(derivations),
                },
            )
            _append(
                session,
                CONTEXT_OPERATION_STATUS,
                self.actor_id,
                asdict(
                    CompactionProgress(
                        self.operation_id,
                        CompactionPhase.COMPLETED,
                        input_tokens=previous.input_tokens,
                        prepared_tokens=measurement.input_tokens,
                        count_kind=measurement.kind,
                    )
                ),
            )
            require_authority(session, scope=scope)
        return generation_id, summaries

    def _input(self, session, scope, summary_id, unit, position, parent):
        # Parent summaries are actual input. Their original message coverage is
        # deliberately recorded separately, never mislabeled as model input.
        sources = (None,) if parent is not None else unit.sources
        for source_position, source in enumerate(sources):
            evidence = _append(
                session,
                CONTEXT_INPUT_RECORDED,
                self.actor_id,
                {
                    "operation_id": self.operation_id,
                    "summary_id": summary_id,
                    "position": position,
                    "source_position": source_position,
                    "role": unit.role,
                    "content_digest": unit.content_digest,
                    "parent_summary_id": parent,
                    "source": None if source is None else asdict(source),
                },
            )
            _link(
                session,
                scope,
                SUMMARY_INPUT,
                self.actor_id,
                ("summary", "brane", summary_id),
                ("input", "brane", parent or source.source_id),
                ("position", "event", evidence.id),
            )

    def record_model_use(self, prepared, terminal):
        """Record actual derived input after the exact model terminal is durable.

        This records an already-attempted effect. Cancellation after dispatch
        cannot erase its provenance or authorize another inference.
        """
        from branespace.kernel.domain.model_context.persistence import (
            CONTEXT_GENERATION_USED,
            GENERATION_MODEL_INPUT,
        )
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            MODEL_INVOCATION_EVENT_SOURCE,
            MODEL_INVOCATION_FAILED_EVENT_TYPE,
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            parse_model_invocation_terminal_payload,
        )

        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            self._require_owned(session)
            if session.events.get_event(terminal.id) != terminal or (
                terminal.source != MODEL_INVOCATION_EVENT_SOURCE
                or terminal.event_type
                not in {
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    MODEL_INVOCATION_FAILED_EVENT_TYPE,
                    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                }
            ):
                raise ContextBudgetError("model terminal evidence changed")
            value = parse_model_invocation_terminal_payload(terminal.payload)
            if (
                value["selected_provider_id"] != prepared.proof.budget.target.provider_id
                or value["selected_model_id"] != prepared.proof.budget.target.model_id
                or value["caller_plugin_id"] != self.actor_id
            ):
                raise ContextBudgetError("model terminal target does not match prepared context")
            publications = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,),
                operation_id=self.operation_id,
            )
            if len(publications) != 1 or (
                publications[0].payload["generation_id"] != prepared.generation_id
                or publications[0].payload["request_digest"]
                != prepared.proof.measurement.request_digest
            ):
                raise ContextBudgetError("prepared context publication mismatch")
            uses = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_USED,),
                invocation_id=value["invocation_id"],
            )
            use = {
                "operation_id": self.operation_id,
                "generation_id": prepared.generation_id,
                "invocation_id": value["invocation_id"],
                "terminal_event_id": terminal.id,
                "request_digest": prepared.proof.measurement.request_digest,
            }
            if uses:
                if (
                    len(uses) != 1
                    or uses[0].source != CONTEXT_EVENT_SOURCE
                    or uses[0].payload != use
                ):
                    raise ContextBudgetError(
                        "model invocation already has different context evidence"
                    )
                from .readback import _require_link

                _require_link(
                    session,
                    GENERATION_MODEL_INPUT,
                    (
                        ("generation", "brane", prepared.generation_id),
                        ("model_invocation", "event", terminal.id),
                    ),
                )
                return
            _append(
                session,
                CONTEXT_GENERATION_USED,
                self.actor_id,
                use,
            )
            _link(
                session,
                scope,
                GENERATION_MODEL_INPUT,
                self.actor_id,
                ("generation", "brane", prepared.generation_id),
                ("model_invocation", "event", terminal.id),
            )
