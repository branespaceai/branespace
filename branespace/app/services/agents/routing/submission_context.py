"""Release only current-authorized, bounded canonical text to routing."""

from dataclasses import replace

from branespace.app.services.agents.routing.context import RoutingContextOwner
from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
    iter_history_before,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal.projections import candidate


def routing_context(*, home, execution, record, profile, binding, generation_id):
    from branespace.app.services.agents.routing_profiles.authority import (
        require_routing_profile_authority,
    )

    binding.require_runtime_current(home, binding.source_roots)
    with routing_session(execution, readonly=True) as (attempts, context):
        session = context.session
        binding.require_session_current(session)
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
                require_personal_scope(session),
                record.session_id,
                record.attempt_id,
                profile,
                binding,
                generation_id,
            )
            owner.require_in_session(session)
            candidates = tuple(
                candidate(turn)
                for turn in iter_history_before(
                    context.turns.history_before,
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
