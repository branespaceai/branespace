"""Release only current-authorized, bounded canonical text to routing."""

from contextlib import nullcontext
from dataclasses import replace

from branespace.app.services.agents.composition_presets.reasoning import profile_effort
from branespace.app.services.agents.routing.context import RoutingContextOwner
from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.agents.routing_profiles.candidates import memory_candidate_aliases
from branespace.app.services.agents.sessions.context.app_history import (
    from_model_scope,
    require_shared,
)
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
    complete_history_before,
    history_body_reader,
)
from branespace.app.services.agents.sessions.personal.projections import candidate


def routing_context(
    *,
    home,
    execution,
    record,
    profile,
    binding,
    generation_id,
    _storage_context=None,
    prompt_observations=None,
):
    from branespace.app.services.agents.routing_profiles.authority import (
        require_routing_profile_authority,
    )

    with (
        routing_session(execution, readonly=True)
        if _storage_context is None
        else nullcontext(_storage_context)
    ) as (attempts, context):
        session = context.session
        binding.require_runtime_current(
            home, binding.source_roots, storage_session=session, transaction_scope=context.scope
        )
        if binding.classifier is None:
            binding.require_session_current(session, scope=context.scope)
            require_routing_profile_authority(
                session.scoped_permissions, record=profile, binding=binding
            )
        current = attempts.get(record.attempt_id)
        if current != record or current.cancellation_requested:
            raise ValueError("Routing context custody changed.")
        source = None
        if binding.classifier is not None:
            owner = RoutingContextOwner(
                execution.provider,
                context.principal_scope,
                record.session_id,
                record.attempt_id,
                profile,
                binding,
                generation_id,
                prompt_observations=prompt_observations,
                memory_candidate_aliases=memory_candidate_aliases(
                    profile.document.candidates, session=session
                ),
                reasoning_effort=profile_effort(
                    session.settings_registry, "routing", profile.profile_id
                ),
            )
            # The model-backed owner checks the routing binding and both sets of
            # grants together in this snapshot, before reading conversation history.
            owner.require_in_session(session, scope=context.scope)
            require_shared(
                session,
                record.session_id,
                lambda: (from_model_scope(session, binding.classifier.authority_scope.payload),),
            )
            candidates = tuple(
                candidate(turn)
                for turn in complete_history_before(
                    context.turns,
                    conversation_id=record.session_id,
                    before_sequence=None,
                )
            )
            source, _ = _materialize_bounded_conversation_history(
                branes=session.branes,
                relations=session.relations,
                objects=session.structured_content,
                conversation_id=record.session_id,
                candidates=candidates,
                defer_bodies=True,
                read_verified_bodies=history_body_reader(
                    session, prompt_observations, record.session_id
                ),
                read_graph_counts=getattr(session, "history_graph_counts", None),
            )
            source = replace(source, context_owner=owner)
        previous = attempts.previous_submission(record.session_id)
        alias = None
        if previous is not None:
            chosen = previous.selected_target
            if any(
                (item.alias, item.family, item.preset_id, item.preset_revision)
                == (chosen.alias, chosen.family, chosen.preset_id, chosen.preset_revision)
                for item in profile.document.candidates
            ):
                alias = chosen.alias
        return source, alias
