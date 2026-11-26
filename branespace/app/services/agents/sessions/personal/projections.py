"""Personal transcript reads under the selected ownership snapshot."""

from contextlib import nullcontext
from dataclasses import asdict, replace

from branespace.app.services.agents.conversations.messages.content import (
    MessageContentReader,
    message_content_batch,
)
from branespace.app.services.agents.sessions.context.history import (
    _require_history_graphs,
    _require_turn_content_graph,
    matches_turn_view_graph,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionTurnAttachmentView,
    AgentSessionView,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_READ_ERRORS,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.personal import artifacts as _artifact_module
from branespace.app.services.agents.sessions.personal.storage import (
    SELECTED_TURN_VIEW_PROFILES,
    personal_turn_session,
)
from branespace.app.services.agents.sessions.projections.acquired_artifacts import (
    ACQUIRED_ARTIFACT_PROFILES,
)
from branespace.app.services.agents.sessions.projections.queries import (
    _read_stored_text_blocks,
    _read_text_blocks,
    _selection_view,
    _summary,
    _token_usage,
    _turn_view,
)
from branespace.app.services.agents.sessions.projections.turn_view import materialize_turn_view
from branespace.app.services.models.context.progress import turn_context_progress as _PROGRESS_READ
from branespace.kernel.domain.agents.sessions.history import ConversationHistoryTurnCandidate
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
)


def candidate(record):
    return ConversationHistoryTurnCandidate(
        turn_id=record.turn_id,
        accepted_event_sequence=record.accepted_event_sequence,
        submitted_message_id=record.submitted_message_id,
        submitted_content_object_id=record.submitted_content_object_id,
        output_message_id=record.output_message_id,
        output_content_object_id=record.output_content_object_id,
        state=record.state,
    )


def private_session_for_turn(store, conversation_id, principal, turn_id):
    read = getattr(store, "get_private_session_for_turn", None)
    return (
        read(conversation_id, principal, turn_id)
        if callable(read)
        else store.get_private_session(conversation_id, principal)
    )


def require_session(context, conversation_id, *, queued_submission=False, turn_id=None):
    record = NotImplemented
    if queued_submission:
        store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
        read = getattr(store, "submission_session", None)
        if callable(read):
            record = read(conversation_id)
    if record is NotImplemented and turn_id is not None:
        record = private_session_for_turn(
            context.session.conversations, conversation_id, context.principal_scope, turn_id
        )
    if record is NotImplemented:
        record = context.session.conversations.get_private_session(
            conversation_id, context.principal_scope
        )
    if record is None:
        raise AgentSessionNotFound("agent session was not found.")
    return record


def inspect_turn(service, context, turn_id):
    if getattr(type(context.turns), "inspect_local", None) is not None:
        current = context.turns.inspect_local(turn_id)
        if current is not NotImplemented:
            return current
    record = context.session.turns.get(turn_id)
    if record is None:
        return context.turns.get(turn_id)
    return _inspect_projected_turn(context, record)


def _inspect_projected_turn(context, record):
    # A supplied record is only a locator. Always acquire its canonical owned
    # facts again in this snapshot before comparing or disclosing the content.
    if record.command_origin != "remote.channel":
        return context.turns.get(record.turn_id)
    # Remote intake has its own custody owner. Inspection uses canonical private
    # conversation inventory; personal worker get/claim does not admit this origin.
    records = context.turns.list_for_conversation(
        conversation_id=record.conversation_id,
        after_sequence=record.accepted_event_sequence - 1,
        limit=1,
    )
    if len(records) != 1 or records[0] != record:
        raise AgentSessionUnavailable("Remote conversation turn facts are unavailable.")
    return record


def _uses_selected_view(service, record):
    # Native profile eligibility is checked by the selected turn participant.
    # Reusing this reader never widens intake or worker profile admission.
    return record.execution_profile in (
        *SELECTED_TURN_VIEW_PROFILES,
        *ACQUIRED_ARTIFACT_PROFILES,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    )


def _has_artifacts(view):
    return view is not None and bool(
        view.attachments or view.output_artifacts or view.acquired_artifacts
    )


def turn_view(service, context, record):
    require_session(context, record.conversation_id)
    current = _inspect_projected_turn(context, record)
    if current != record:
        raise AgentSessionUnavailable("The durable personal turn changed before disclosure.")
    return _view_from_current_turn(service, context, current)


def _view_from_current_turn(service, context, record):
    """Materialize the canonical record just acquired in this private snapshot."""
    return _views_from_current_turns(service, context, record.conversation_id, (record,))[0]


def submitted_text_in_snapshot(service, context, record):
    """Read the claimed message after its owner and current claim were acquired here."""
    if not _uses_selected_view(service, record):
        view = turn_view(service, context, record)
        return view.submitted_text_blocks, view.submitted_content_error
    _require_turn_content_graph(
        branes=context.session.branes,
        relations=context.session.relations,
        conversation_id=record.conversation_id,
        candidate=candidate(record),
        read_graph_counts=getattr(context.session, "history_graph_counts", None),
    )
    return _read_text_blocks(
        context.session,
        record.submitted_message_id,
        record.submitted_content_object_id,
    )


def _views_from_current_turns(service, context, session_id, records):
    from .artifacts import read_acquired_artifacts, read_output_artifacts, require_attachments

    selected = tuple(record for record in records if _uses_selected_view(service, record))
    artifacts = {}
    bodies = []
    for record in selected:
        require_attachments(service, context, record.attachments, record=record)
        artifacts[record.turn_id] = (
            read_output_artifacts(context, record),
            read_acquired_artifacts(service, context, record),
        )
        bodies.append((record.submitted_message_id, record.submitted_content_object_id))
        if record.output_content_object_id is not None:
            bodies.append((record.output_message_id, record.output_content_object_id))
    if selected:
        _require_history_graphs(
            context.session.branes,
            context.session.relations,
            session_id,
            tuple(candidate(record) for record in selected),
            read_graph_counts=getattr(context.session, "history_graph_counts", None),
        )
    views = []
    batch = (
        message_content_batch(context.session.structured_content, tuple(bodies))
        if selected
        else nullcontext()
    )
    with batch as content:
        for record in records:
            if record.turn_id in artifacts:
                views.append(
                    _selected_turn_view(context, record, content, *artifacts[record.turn_id])
                )
            else:
                service._execution.require_legacy()
                views.append(_turn_view(service.app_home, record, usage={}, context=context))
    return tuple(views)


def _selected_turn_view(context, record, content, artifacts, acquired):
    submitted, submitted_error = _read_stored_text_blocks(
        content, record.submitted_message_id, record.submitted_content_object_id
    )
    output, output_error = (
        ((), None)
        if record.output_content_object_id is None
        else _read_stored_text_blocks(
            content, record.output_message_id, record.output_content_object_id
        )
    )
    # Optional observations never fall back to another selected destination.
    from branespace.app.services.models.context.progress import turn_context_progress

    return materialize_turn_view(
        context_compaction=turn_context_progress(context.session, context.principal_scope, record),
        record=record,
        selection=_selection_view(record.selection),
        usage={},
        submitted_blocks=submitted,
        submitted_error=submitted_error,
        output_blocks=output,
        output_error=output_error,
        output_artifacts=artifacts,
        output_artifacts_error=None,
        acquired_artifacts=acquired,
        acquired_artifacts_error=None,
        first_versions=_first_attachment_versions(context, record),
    )


def inspected_turn_text(service, session_id, turn_id, *, include_progress):
    from branespace.app.services.agents.sessions.personal import artifacts
    from branespace.app.services.agents.sessions.personal.artifacts import completion_artifact_facts
    from branespace.app.services.models.context import progress
    from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
    from branespace.kernel.domain.substrate.message_content import (
        MessageContentValidationError,
        message_content_payload_from_bytes,
    )
    from branespace.kernel.ports.agents.personal_turns import PersonalTurnViewFacts

    execution = service._execution
    acquire = getattr(execution.provider, "personal_turn_view_facts", None)
    if (
        not callable(acquire)
        or execution.expected_history is None
        or any(globals().get(name) is not original for name, original in _VIEW_READERS)
        or any(getattr(artifacts, name) is not method for name, method in _ARTIFACT_READERS)
        or include_progress
        and progress.turn_context_progress is not _PROGRESS_READ
        or MessageContentReader.get_bounded is not _MESSAGE_READ
    ):
        return NotImplemented
    facts = acquire(
        execution.expected_history,
        session_id,
        turn_id,
        execution.view_profiles,
        include_progress=include_progress,
    )
    if facts is NotImplemented:
        return NotImplemented
    if (
        type(facts) is not PersonalTurnViewFacts
        or facts.session.conversation_id != session_id
        or facts.turn.conversation_id != session_id
        or facts.turn.turn_id != turn_id
    ):
        raise AgentSessionUnavailable("The private turn inspection differs from its request.")
    record = facts.turn
    if (
        record.attachments
        or not _uses_selected_view(service, record)
        or record.execution_profile in ACQUIRED_ARTIFACT_PROFILES
        or record.state is AgentSessionTurnState.COMPLETED
        and completion_artifact_facts(record, facts.latest_turn_event)
        or not matches_turn_view_graph(session_id, candidate(record), facts.branes, facts.relations)
    ):
        return NotImplemented
    requested = [(record.submitted_message_id, record.submitted_content_object_id)]
    if record.output_content_object_id is not None:
        requested.append((record.output_message_id, record.output_content_object_id))
    if tuple((message, identity) for message, identity, _ in facts.bodies) != tuple(requested):
        raise AgentSessionUnavailable(
            "The private turn content differs from its canonical selectors."
        )
    try:
        blocks = [
            tuple(block["text"] for block in message_content_payload_from_bytes(content)["blocks"])
            for _, _, content in facts.bodies
        ]
    except MessageContentValidationError:
        return NotImplemented
    return facts, blocks


def _closed_turn_view(service, session_id, turn_id):
    from branespace.app.services.models.context.progress import turn_progress_from_events

    selected = inspected_turn_text(service, session_id, turn_id, include_progress=True)
    if selected is NotImplemented:
        return NotImplemented
    facts, blocks = selected
    record = facts.turn
    view = materialize_turn_view(
        record=record,
        selection=_selection_view(record.selection),
        usage={},
        submitted_blocks=blocks[0],
        submitted_error=None,
        output_blocks=blocks[1] if len(blocks) == 2 else (),
        output_error=None,
        output_artifacts=(),
        output_artifacts_error=None,
        acquired_artifacts=(),
        acquired_artifacts_error=None,
        first_versions=frozenset(),
        context_compaction=turn_progress_from_events(
            record, facts.context_start, facts.context_status
        ),
    )
    return _observe_usage(service, (record,), (view,))[0]


def get_turn(service, *, session_id, turn_id):
    view = _closed_turn_view(service, session_id, turn_id)
    if view is not NotImplemented:
        return view
    with personal_turn_session(
        service._execution, readonly=True, profiles=service._execution.view_profiles
    ) as context:
        require_session(context, session_id)
        record = inspect_turn(service, context, turn_id)
        if record is None or record.conversation_id != session_id:
            raise AgentSessionNotFound("agent session turn was not found.")
        view = _view_from_current_turn(service, context, record)
        history = (
            context.session.history.require_current(context.session.admitted_history)
            if _has_artifacts(view)
            else None
        )
        principal = context.principal_scope
    return _observe_with_artifact_authority(
        service, (record,), (view,), history=history, principal=principal
    )[0]


def get_session(service, *, session_id, after_sequence, normalized_limit):
    with personal_turn_session(
        service._execution, readonly=True, profiles=service._execution.view_profiles
    ) as context:
        record = require_session(context, session_id)
        rows = context.turns.list_for_conversation(
            conversation_id=session_id,
            limit=normalized_limit + 1,
            after_sequence=after_sequence,
        )
        page = rows[:normalized_limit]
        local = tuple(turn for turn in page if turn.command_origin != "remote.channel")
        if (
            local
            and context.turns.get_many(
                tuple(turn.turn_id for turn in local),
                conversation_id=session_id,
            )
            != local
        ):
            raise AgentSessionUnavailable("The durable personal turn changed before disclosure.")
        for turn in page:
            if turn.command_origin == "remote.channel":
                _inspect_projected_turn(context, turn)
        views = _views_from_current_turns(service, context, session_id, page)
        history = (
            context.session.history.require_current(context.session.admitted_history)
            if any(_has_artifacts(view) for view in views)
            else None
        )
        principal = context.principal_scope
        result = AgentSessionView(
            summary=_summary(context.session, record),
            turns=(),
            has_more=len(rows) > normalized_limit,
            next_cursor=page[-1].accepted_event_sequence if page else after_sequence,
        )
    return replace(
        result,
        turns=_observe_with_artifact_authority(
            service, page, views, history=history, principal=principal
        ),
    )


def _observe_with_artifact_authority(service, records, views, *, history, principal):
    observed = _observe_usage(service, records, views)
    if history is None:
        return observed
    current_views = list(observed)
    from .artifacts import read_acquired_artifacts, read_output_artifacts, require_attachments

    # Optional observations run outside the content snapshot. Their completion
    # cannot release artifact metadata whose ownership was withdrawn.
    with personal_turn_session(
        service._execution, readonly=True, profiles=service._execution.view_profiles
    ) as context:
        context.session.history.require_current(history)
        if context.principal_scope != principal:
            raise AgentSessionUnavailable("Artifact reader identity changed.")
        for index, (record, view) in enumerate(zip(records, observed, strict=True)):
            if not _has_artifacts(view) or not _uses_selected_view(service, record):
                continue
            require_session(context, record.conversation_id)
            current = inspect_turn(service, context, record.turn_id)
            if current is None:
                raise AgentSessionNotFound("agent session turn was not found.")
            if current != record:
                # Normal progress may commit during optional usage observation.
                # Rebuild inside this fresh authority snapshot, including every
                # private artifact/content check; old observations grant no read.
                current_views[index] = _view_from_current_turn(service, context, current)
                continue
            require_attachments(service, context, current.attachments, record=current)
            if (
                tuple(asdict(item) for item in read_output_artifacts(context, current))
                != tuple(asdict(item) for item in view.output_artifacts)
                or tuple(
                    AgentSessionTurnAttachmentView(**asdict(item))
                    for item in read_acquired_artifacts(service, context, current)
                )
                != view.acquired_artifacts
            ):
                raise AgentSessionUnavailable("Artifact metadata authority changed.")
    return tuple(current_views)


def _observe_usage(service, records, views):
    """ADR-168 observation has its own transaction after content custody closes."""
    statistics = service._execution.statistics
    usage = (
        {} if statistics is None else _token_usage(service.app_home, records, repository=statistics)
    )
    return tuple(
        replace(view, token_usage=usage.get(record.agent_run_invocation_id))
        for record, view in zip(records, views, strict=True)
    )


def submission_turn_id(service, *, session_id, authority_scope, agent_provider_id, idempotency_key):
    scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
        command_origin="local.http",
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
        requested_provider_id=agent_provider_id,
    )
    with personal_turn_session(
        service._execution, readonly=True, profiles=service._execution.view_profiles
    ) as context:
        session = require_session(context, session_id)
        receipt = context.session.idempotency.get(scope=scope, idempotency_key=idempotency_key)
        if receipt is None or receipt.state is not CommandIdempotencyRecordState.COMPLETED:
            return None
        if receipt.invocation_id is None:
            return None
        turn = context.turns.get(receipt.invocation_id)
        if (
            turn is None
            or turn.conversation_id != session_id
            or turn.selection.agent_provider_id != agent_provider_id
            or session.archived
        ):
            return None
        if (receipt.trace_event_id, receipt.trace_event_sequence) != (
            turn.accepted_event_id,
            turn.accepted_event_sequence,
        ):
            raise AgentSessionUnavailable("Turn receipt differs from its canonical acceptance.")
        return turn.turn_id


def _first_attachment_versions(context, record):
    if not record.attachments:
        return frozenset()
    try:
        return context.turns.first_appearance_attachment_versions(record)
    except _SESSION_READ_ERRORS:
        # Proven turn/content remain readable when optional origin enrichment is unavailable.
        return None


_VIEW_READERS = tuple(
    (name, globals()[name])
    for name in (
        "require_session",
        "inspect_turn",
        "_require_history_graphs",
        "message_content_batch",
        "_read_stored_text_blocks",
        "_view_from_current_turn",
        "_views_from_current_turns",
        "_selected_turn_view",
        "_first_attachment_versions",
    )
)
_MESSAGE_READ = MessageContentReader.get_bounded


_ARTIFACT_READERS = tuple(
    (name, getattr(_artifact_module, name))
    for name in (
        "require_attachments",
        "read_output_artifacts",
        "read_acquired_artifacts",
    )
)
