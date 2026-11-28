"""Selected-database compaction journal and atomic derived-generation publication.

All identifiers use the existing brane/event/relation substrate. Bodies use its
transactional structured-content store. This module never opens a database by
path, issues SQL, or changes a source message.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from inspect import getattr_static

from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import (
    CompactionProgress,
    ContextUnit,
    SummaryDerivation,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STATUS,
    CONTEXT_TERMINAL_PHASES,
    CONVERSATION_CONTEXT_OPERATION,
    context_operation_status,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.models.context_journal import (
    ContextBeginCommand,
    ContextProgressCommand,
    ContextPublicationCommand,
    ContextPublicationRequest,
    ContextPublicationSummary,
    ContextPublicationUnit,
)
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError
from branespace.kernel.services.branes.identity_facts import require_relation_fact
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership

_TERMINAL = CONTEXT_TERMINAL_PHASES
_NO_CLEANUP_WITNESS = object()


@dataclass(frozen=True, slots=True)
class ContextPublication:
    """Returned after commit and cleanup; terminal progress is a past receipt."""

    generation_id: str
    summaries: dict[str, str]
    completion: CompactionProgress


@contextmanager
def _journal_transaction(provider, *, admitted=False, expected_history=None):
    """Keep a completed commit distinct from a subsequent cleanup failure."""
    committed = False
    try:
        with provider.phase_session(
            **({} if expected_history is None else {"expected_history": expected_history})
        ) as owner:
            boundary = owner.admitted_transaction() if admitted else owner.transaction()
            with boundary as entry:
                session, scope = entry[:2]
                yield session, scope
            committed = True
        confirmed = getattr(owner, "closed_cleanup_confirmed", _NO_CLEANUP_WITNESS)
        if confirmed is _NO_CLEANUP_WITNESS:
            if (
                getattr_static(session, "_fact_cleanup_receipt", _NO_CLEANUP_WITNESS)
                is _NO_CLEANUP_WITNESS
            ):
                return  # An opaque provider attests cleanup by returning from its phase.
            confirmed = getattr(session._fact_cleanup_receipt, "confirmed", False)
        if confirmed is not True:
            raise TransactionCommittedCleanupError("Context writer cleanup is unconfirmed.")
    except TransactionCommittedCleanupError:
        raise
    except BaseException as error:
        if committed:
            raise TransactionCommittedCleanupError(
                "Committed Context writer cleanup is unconfirmed."
            ) from error
        raise


def _registry(session):
    return session.brane_commands


def _require_owned(session, resource_id, principal, brane_type=None):
    return _require_owned_typed(session, resource_id, principal, brane_type)


def _require_owned_typed(session, resource_id, principal, brane_type=None):
    """The ownership graph proves its resource type and canonical creation."""
    session.ownership.require_private_scope(principal)
    if session.ownership.get_owned(resource_id, principal, brane_type=brane_type) is None:
        raise ResourceAuthorityError("Context resource is unavailable.")


def _append(session, scope, kind, actor, payload):
    if kind == CONTEXT_OPERATION_STATUS:
        # Revision is the canonical event sequence, projected after append.
        payload = {
            key: value for key, value in payload.items() if value is not None and key != "revision"
        }
    return session.events.append_in_current_transaction(
        scope=scope, event_type=kind, actor_id=actor, source=CONTEXT_EVENT_SOURCE, payload=payload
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


def _validate_sources(journal, session, scope, sources, validator):
    """Validate one original source boundary under its exact writer observation."""
    return _validate_sources_observed(journal, session, scope, sources, validator)


def _validate_sources_observed(journal, session, scope, sources, validator):
    from .sources import try_validate_message_sources

    if not try_validate_message_sources(journal, session, scope, sources, validator):
        for source in sources:
            validator(session, scope, source)


def _publication_unit(unit):
    if type(unit) is not ContextUnit:
        raise ContextBudgetError("context publication unit is invalid")
    unit.__post_init__()
    return ContextPublicationUnit(
        unit.handle,
        unit.role,
        tuple(replace(source) for source in unit.sources),
        unit.compactable,
        unit.splittable,
        unit.content_digest,
    )


def _publication_sources(journal, session, scope, sources, validator, *, batch_only=False):
    borrowed = tuple(replace(source) for source in sources)
    if batch_only:
        from .sources import try_validate_message_sources

        if not try_validate_message_sources(journal, session, scope, borrowed, validator):
            return False
    else:
        _validate_sources(journal, session, scope, borrowed, validator)
    for source in borrowed:
        source.__post_init__()
    if borrowed != sources:
        raise ContextBudgetError("context source validator changed its supplied coverage")
    return True


class ContextJournal:
    def __init__(
        self,
        *,
        storage_provider,
        principal,
        conversation_id,
        operation_id,
        actor_id,
    ):
        self.provider, self.principal, self.conversation_id = (
            storage_provider,
            principal,
            conversation_id,
        )
        self.operation_id, self.actor_id = operation_id, actor_id
        self._generation_namespace = None
        self._history = None

    @classmethod
    def begin(
        cls,
        *,
        storage_provider,
        principal,
        conversation_id,
        actor_id,
        require_authority,
        model_target,
        compaction_provider_id,
        profile_revision,
        turn_id=None,
        process_generation,
        compaction_revision=None,
        routing_attempt_id=None,
        expected_history=None,
    ):
        command = ContextBeginCommand(
            principal=principal,
            conversation_id=conversation_id,
            actor_id=actor_id,
            model_target=model_target,
            compaction_provider_id=compaction_provider_id,
            profile_revision=profile_revision,
            process_generation=process_generation,
            turn_id=turn_id,
            routing_attempt_id=routing_attempt_id,
            compaction_revision=compaction_revision,
        )
        with _journal_transaction(
            storage_provider, admitted=True, expected_history=expected_history
        ) as (session, scope):
            session.require_participants(scope)
            require_authority(session, scope=scope)
            operation_id = session.apply_context_begin(command, scope=scope)
            history = session.admitted_history
        return cls.from_committed_begin(
            storage_provider, command, operation_id, expected_history=history
        )

    @classmethod
    def from_committed_begin(
        cls, storage_provider, command, operation_id, *, expected_history=None
    ):
        from branespace.kernel.domain.model_context.record_deltas import generation_namespace

        journal = cls(
            storage_provider=storage_provider,
            principal=command.principal,
            conversation_id=command.conversation_id,
            operation_id=operation_id,
            actor_id=command.actor_id,
        )
        journal._generation_namespace = generation_namespace(asdict(command))
        journal._history = expected_history
        return journal

    def record_progress(self, progress):
        if type(progress) is not CompactionProgress or progress.operation_id != self.operation_id:
            raise ContextBudgetError("context progress identity mismatch")
        return self.provider.record_context_progress(
            ContextProgressCommand(self.principal, self.conversation_id, self.actor_id, progress),
            **({} if self._history is None else {"expected_history": self._history}),
        )

    def read_status(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return context_operation_status(self.owned_status_events(session), self.operation_id)

    def owned_status_events(self, session):
        read = getattr(type(session), "read_owned_context_status", None)
        if read is not None:
            events = read(session, self.principal, self.conversation_id, self.operation_id)
            if events is not NotImplemented:
                return events
        self._require_owned(session)
        return session.events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STATUS,),
            operation_id=self.operation_id,
        )

    def _require_owned(self, session):
        ids = self.conversation_id, self.operation_id
        if len(set(ids)) != 2:
            raise ResourceAuthorityError("Context operation is unavailable.")
        kinds = "core.conversation", CONTEXT_OPERATION_BRANE
        read = getattr(session.ownership, "get_owned_branes", None)
        if not callable(read):
            for identity, kind in zip(ids, kinds, strict=True):
                _require_owned(session, identity, self.principal, kind)
        else:
            session.ownership.require_private_scope(self.principal)
            resources = read(ids, self.principal)
            if any(
                value is None or value.id != identity or value.brane_type != kind
                for value, identity, kind in zip(resources, ids, kinds, strict=True)
            ):
                raise ResourceAuthorityError("Context resource is unavailable.")
        entries = session.relations.read_adjacency_window(
            anchor_target_type="brane",
            anchor_target_id=self.operation_id,
            relation_type=CONVERSATION_CONTEXT_OPERATION,
            limit=2,
        )
        relation_ids = {entry.relation_id for entry in entries}
        if len(relation_ids) != 1:
            raise ResourceAuthorityError("Context operation is unavailable.")
        relation_id = next(iter(relation_ids))
        relation = session.relations.get_relations((relation_id,)).get(relation_id)
        if relation is not None and relation.id != relation_id:
            raise ResourceAuthorityError("Context operation is unavailable.")
        require_relation_fact(
            relation,
            None if relation is None else session.events.get_event(relation.source_event_id),
            relation_type=CONVERSATION_CONTEXT_OPERATION,
            participants=(
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, self.conversation_id, 1
                ),
                RelationParticipant("operation", RelationTargetType.BRANE, self.operation_id, 2),
            ),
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
        from .readback import require_summary_unit

        units, derivations, omitted_sources = (
            tuple(units),
            tuple(derivations),
            tuple(omitted_sources),
        )
        summaries = dict(summary_sources or {})
        if any(
            type(k) is not str or not k or type(v) is not str or not v for k, v in summaries.items()
        ):
            raise ContextBudgetError("context summary selectors are invalid")
        captured_units = tuple(_publication_unit(item) for item in units)
        captured_derivations = []
        for derived in derivations:
            if type(derived) is not SummaryDerivation:
                raise ContextBudgetError("context derivation is invalid")
            captured_derivations.append(
                (
                    _publication_unit(derived.summary),
                    tuple(_publication_unit(item) for item in derived.inputs),
                )
            )
            derived.__post_init__()
        omitted = tuple(replace(source) for source in omitted_sources)
        request = ContextPublicationRequest(
            self.principal,
            self.conversation_id,
            self.operation_id,
            self.actor_id,
            self._generation_namespace,
        )
        captured = ContextPublicationCommand(
            request,
            captured_units,
            (),
            tuple(summaries.items()),
            omitted,
            replace(measurement),
            budget.commitment,
        )
        original_provider, history = self.provider, self._history

        def require_binding():
            if (
                self.provider is not original_provider
                or self._history != history
                or ContextPublicationRequest(
                    self.principal,
                    self.conversation_id,
                    self.operation_id,
                    self.actor_id,
                    self._generation_namespace,
                )
                != request
            ):
                raise ContextBudgetError("context publication owner changed")

        with _journal_transaction(original_provider, admitted=True, expected_history=history) as (
            session,
            scope,
        ):
            session.require_participants(scope)
            require_authority(session, scope=scope)
            require_binding()
            session.prepare_context_publication(request, scope=scope)
            built, prepared = {}, []

            def validate_summary(item, captured):
                if captured.handle in built:
                    previous = built[captured.handle]
                    if (
                        previous.unit.sources != captured.sources
                        or previous.text != item.materialized_text
                    ):
                        raise ContextBudgetError(
                            "summary does not match prepared content and coverage"
                        )
                else:
                    parent = summaries.get(captured.handle)
                    if parent is None:
                        raise ContextBudgetError("summary parent unavailable")
                    require_summary_unit(session, self, parent, item)

            for derived, (saved, inputs) in zip(derivations, captured_derivations, strict=True):
                _publication_sources(self, session, scope, saved.sources, validate_source)
                text = derived.summary.materialized_text
                for item, input_saved in zip(derived.inputs, inputs, strict=True):
                    if input_saved.role == "summary":
                        validate_summary(item, input_saved)
                value = ContextPublicationSummary(saved, inputs, text)
                prepared.append(value)
                built[saved.handle] = value
            position = 0
            while position < len(captured_units):
                saved = captured_units[position]
                if saved.role == "summary":
                    _publication_sources(self, session, scope, saved.sources, validate_source)
                    validate_summary(units[position], saved)
                    position += 1
                    continue
                end = position + 1
                while end < len(captured_units) and captured_units[end].role != "summary":
                    end += 1
                # No deferred text, plugin callback or write occurs between
                # these ordinary units. Prove their source graphs as one set;
                # unknown validators/tool sources keep their original order.
                group = captured_units[position:end]
                sources = tuple(source for unit in group for source in unit.sources)
                if not _publication_sources(
                    self, session, scope, sources, validate_source, batch_only=True
                ):
                    for unit in group:
                        _publication_sources(self, session, scope, unit.sources, validate_source)
                position = end
            # Caller readers/validators ran before the closed command. Their
            # mutation witness is checked by apply; no altered input is adopted.
            originals = list(zip(units, captured_units, strict=True))
            for derived, (saved, inputs) in zip(derivations, captured_derivations, strict=True):
                originals.append((derived.summary, saved))
                originals.extend(zip(derived.inputs, inputs, strict=True))
            if (
                any(_publication_unit(item) != captured for item, captured in originals)
                or omitted != omitted_sources
            ):
                raise ContextBudgetError("context publication inputs changed")
            require_binding()
            if (
                replace(captured, measurement=measurement, budget_commitment=budget.commitment)
                != captured
            ):
                raise ContextBudgetError("context publication measurement changed")
            command = replace(captured, summaries=tuple(prepared))
            result = session.apply_context_publication(command, scope=scope)
            require_binding()
        return ContextPublication(*result)

    def record_model_use(self, prepared, terminal):
        """Standalone settlement for callers that do not own a model writer."""
        with _journal_transaction(self.provider, expected_history=self._history) as (
            session,
            scope,
        ):
            self.record_model_use_in_session(prepared, terminal, session=session, scope=scope)

    def record_model_use_in_session(self, prepared, terminal, *, session, scope):
        """Join actual input provenance to the caller's original model settlement.

        Facts remain provisional until that owner commits and closes cleanly.
        Cancellation after dispatch cannot erase provenance or authorize replay.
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

        session.require_participants(scope)
        grouped = NotImplemented
        read = getattr(type(session), "read_model_settlement_inputs", None)
        if (
            read is not None
            and getattr(self._require_owned, "__func__", None) is _JOURNAL_OWNERSHIP
            and require_relation_fact is _JOURNAL_RELATION_VALIDATOR
        ):
            grouped = read(
                session,
                self.principal,
                self.conversation_id,
                self.operation_id,
                terminal.id,
                terminal.payload.get("invocation_id"),
                prepared.generation_id,
                scope=scope,
            )
        if grouped is NotImplemented:
            self._require_owned(session)
            stored = session.events.get_event(terminal.id)
        else:
            stored, publications, uses = grouped
        if stored != terminal or (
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
        self._require_model_target(prepared, value)
        windows = getattr(session.events, "read_event_windows", None)
        if grouped is NotImplemented and windows is None:
            publications = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,),
                operation_id=self.operation_id,
            )
        elif grouped is NotImplemented:
            publications, uses = windows(
                (
                    EventReadWindow(
                        (CONTEXT_GENERATION_PUBLISHED,), 2, operation_id=self.operation_id
                    ),
                    EventReadWindow(
                        (CONTEXT_GENERATION_USED,), 2, invocation_id=value["invocation_id"]
                    ),
                )
            )
        self._require_publication(prepared, publications)
        if grouped is NotImplemented and windows is None:
            uses = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_USED,),
                invocation_id=value["invocation_id"],
            )
        use = self._use(prepared, value["invocation_id"], terminal.id)
        if uses:
            if len(uses) != 1 or uses[0].source != CONTEXT_EVENT_SOURCE or uses[0].payload != use:
                raise ContextBudgetError("model invocation already has different context evidence")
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
        append = getattr(type(session), "append_context_model_use", None)
        if (
            grouped is not NotImplemented
            and append is not None
            and _append is _JOURNAL_APPEND
            and _link is _JOURNAL_LINK
            and append(session, use, self.actor_id, scope=scope) is not NotImplemented
        ):
            return
        _append(
            session,
            scope,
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

    def _require_model_target(self, prepared, payload):
        target = prepared.proof.budget.target
        if (
            payload["selected_provider_id"] != target.provider_id
            or payload["selected_model_id"] != target.model_id
            or payload["caller_plugin_id"] != self.actor_id
        ):
            raise ContextBudgetError("model terminal target does not match prepared context")

    def _require_publication(self, prepared, publications):
        if (
            len(publications) != 1
            or publications[0].payload["generation_id"] != prepared.generation_id
            or publications[0].payload["request_digest"]
            != prepared.proof.measurement.request_digest
        ):
            raise ContextBudgetError("prepared context publication mismatch")

    def _use(self, prepared, invocation_id, terminal_id):
        return dict(
            operation_id=self.operation_id,
            generation_id=prepared.generation_id,
            invocation_id=invocation_id,
            terminal_event_id=terminal_id,
            request_digest=prepared.proof.measurement.request_digest,
        )


def publish_model_return(journal, prepared, returning, *, session, scope):
    """Publish the returning invocation and its exact context edge in their existing settlement."""
    from uuid import uuid4

    from branespace.kernel.domain.models.model_invocations import (
        parse_model_invocation_terminal_payload,
    )

    read = getattr(type(session), "read_model_settlement_inputs", None)
    append = getattr(type(session), "append_context_model_use", None)
    if (
        type(journal) is not ContextJournal
        or read is None
        or append is None
        or getattr(journal.record_model_use_in_session, "__func__", None) is not _JOURNAL_MODEL_USE
        or getattr(journal._require_owned, "__func__", None) is not _JOURNAL_OWNERSHIP
        or _append is not _JOURNAL_APPEND
        or _link is not _JOURNAL_LINK
        or require_relation_fact is not _JOURNAL_RELATION_VALIDATOR
    ):
        return NotImplemented
    session.require_participants(scope)
    payload = parse_model_invocation_terminal_payload(returning[0]["payload"])
    journal._require_model_target(prepared, payload)
    identity = str(uuid4())
    use = journal._use(prepared, payload["invocation_id"], identity)
    inputs = read(
        session,
        journal.principal,
        journal.conversation_id,
        journal.operation_id,
        identity,
        payload["invocation_id"],
        prepared.generation_id,
        scope=scope,
    )
    if inputs is NotImplemented:
        return NotImplemented
    stored, publications, prior = inputs
    if stored is not None or prior:
        raise ContextBudgetError("model invocation already has different context evidence")
    journal._require_publication(prepared, publications)
    actual = append(session, use, journal.actor_id, scope=scope, returning=returning)
    if actual is NotImplemented:
        return NotImplemented
    session.require_participants(scope)
    return actual[0][: len(returning)]


_JOURNAL_OWNERSHIP = ContextJournal._require_owned
_JOURNAL_MODEL_USE = ContextJournal.record_model_use_in_session
_JOURNAL_RELATION_VALIDATOR = require_relation_fact
_JOURNAL_APPEND = _append
_JOURNAL_LINK = _link
