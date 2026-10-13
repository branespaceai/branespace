"""Release only current-authorized, bounded canonical text to routing."""

from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
)
from branespace.app.services.agents.sessions.personal.projections import candidate
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore


def routing_context(*, home, execution, record, profile, binding):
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
        candidates = tuple(
            candidate(turn)
            for turn in context.turns.history_before(
                conversation_id=record.session_id,
                before_sequence=None,
                limit=8,
            )
        )
        source, _ = _materialize_bounded_conversation_history(
            branes=session.branes,
            relations=session.relations,
            objects=LocalObjectStore(root=home / "objects"),
            conversation_id=record.session_id,
            candidates=candidates,
        )
        blocks = tuple(
            f"{message.role}: " + "\n".join(message.text_blocks) for message in source.messages
        )
        if source.truncated or len("\n\n".join(blocks).encode("utf-8")) > 65_536:
            raise ValueError("Selected routing context exceeds its bound.")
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
        return blocks, alias
