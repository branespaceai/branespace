"""History selection and submitted content under the exact personal turn claim."""

from dataclasses import replace

from branespace.app.services.agents.composition_presets.reasoning import profile_effort
from branespace.app.services.agents.sessions.context.app_history import (
    from_model_scope,
    require_shared,
)
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
    complete_history_before,
    history_body_reader,
)
from branespace.app.services.agents.sessions.context.selection import record_context_selection
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_claimed_record,
    _require_current_claim,
)
from branespace.app.services.agents.sessions.personal.projections import (
    candidate,
    require_session,
    submitted_text_in_snapshot,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_operation,
    personal_turn_session,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    CONVERSATION_HISTORY_SELECTION_DIGEST,
)
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead


def read_submitted_text_blocks(service, *, claimed, generation_id):
    from .artifacts import require_attachments

    _require_claimed_record(claimed, generation_id=generation_id)
    with (
        personal_operation("submitted personal content could not be read."),
        personal_turn_session(
            service._execution,
            readonly=True,
            private_read=PersonalConversationRead(claimed.conversation_id, claimed.turn_id),
        ) as context,
    ):
        require_session(context, claimed.conversation_id, turn_id=claimed.turn_id)
        current = context.turns.get(claimed.turn_id)
        _require_current_claim(current, claimed=claimed, generation_id=generation_id)
        if current.conversation_id != claimed.conversation_id:
            raise AgentSessionConflict("Submitted content belongs to another conversation.")
        require_attachments(service, context, current.attachments, record=current)
        submitted, error = submitted_text_in_snapshot(service, context, current)
        if error is not None:
            raise AgentSessionUnavailable("submitted turn content is unavailable.")
        return submitted


def read_bounded_conversation_history(
    service,
    *,
    claimed,
    generation_id,
    authority_revalidator,
    actor_id,
    context_activity_sink=None,
    _prompt_lifetime=None,
):
    _require_claimed_record(claimed, generation_id=generation_id)
    if not agent_run_execution_profile_uses_conversation_history(claimed.execution_profile):
        raise AgentSessionConflict(
            "conversation history is unavailable for this execution profile."
        )
    with (
        personal_operation("conversation history could not be selected."),
        personal_turn_session(
            service._execution,
            private_read=PersonalConversationRead(
                claimed.conversation_id,
                claimed.turn_id,
                model_preset_id=claimed.selection.preset_id,
                selection_history=True,
            ),
        ) as context,
    ):
        require_session(context, claimed.conversation_id, turn_id=claimed.turn_id)
        current = context.turns.get(claimed.turn_id)
        _require_current_claim(current, claimed=claimed, generation_id=generation_id)
        # Runtime publication and both exact grants are checked by the
        # trusted invocation owner in this very writer before object access.
        authority_revalidator(context.session, context.scope)
        require_shared(
            context.session,
            claimed.conversation_id,
            lambda: (from_model_scope(context.session, authority_revalidator.model_scope.payload),),
        )
        records = complete_history_before(
            context.turns,
            conversation_id=claimed.conversation_id,
            before_sequence=claimed.accepted_event_sequence,
        )
        profile = context.session.presets.get(claimed.selection.preset_id)
        compaction = profile is not None and profile.document.compaction_provider_id is not None
        observed = None
        if (
            compaction
            and _prompt_lifetime is not None
            and context.session.admitted_history is not None
        ):
            from branespace.app.services.agents.tools.preparation.observations import (
                PreparationObservations,
            )

            observed = _prompt_lifetime.enter_context(
                PreparationObservations(
                    provider=service._execution.provider,
                    history=context.session.admitted_history,
                    require_local=lambda: _require_claimed_record(
                        claimed, generation_id=generation_id
                    ),
                )
            )
        source, selected_turns = _materialize_bounded_conversation_history(
            branes=context.session.branes,
            relations=context.session.relations,
            objects=context.session.structured_content,
            conversation_id=claimed.conversation_id,
            candidates=tuple(candidate(record) for record in records),
            defer_bodies=compaction,
            read_verified_bodies=history_body_reader(
                context.session, observed, claimed.conversation_id
            ),
            read_graph_counts=getattr(context.session, "history_graph_counts", None),
        )
        effort = profile_effort(
            context.session.settings_registry, "model-only", claimed.selection.preset_id
        )
        if compaction:
            from branespace.app.services.models.context.sources import ConversationContextOwner

            source = replace(
                source,
                context_owner=ConversationContextOwner(
                    service._execution.provider,
                    context.principal_scope,
                    claimed,
                    generation_id,
                    context_activity_sink,
                    profile_record=profile,
                    reasoning_effort=effort,
                    prompt_observations=observed,
                    history_pin=service._execution.expected_history,
                ),
            )
        elif effort is not None:
            source = replace(source, reasoning_effort=effort)
        record_context_selection(
            context.session.events,
            transaction_scope=context.scope,
            actor_id=actor_id,
            payload={
                "turn_id": claimed.turn_id,
                "conversation_id": claimed.conversation_id,
                "execution_profile": claimed.execution_profile,
                "agent_provider_id": claimed.conversation_authority_agent_provider_id,
                "agent_provider_plugin_id": claimed.conversation_authority_agent_provider_plugin_id,
                "candidate_watermark": claimed.accepted_event_sequence,
                "selection_contract_digest": CONVERSATION_HISTORY_SELECTION_DIGEST,
                "truncated": source.truncated,
                "selected_turns": selected_turns,
            },
        )
    return source
