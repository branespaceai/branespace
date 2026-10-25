"""Private conversation custody for derived model context in the selected store."""

from dataclasses import dataclass, field, replace
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.storage import owned_message_parent
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import (
    CompactionCancelled,
    ContextSourceSpan,
    ContextTextReference,
    ContextUnit,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import ObjectId

from .journal import _require_owned
from .readback import _require_link


def conversation_units(messages, *, owner=None):
    result = []
    for message in messages:
        if message.content_object_id is None:
            raise ContextBudgetError("canonical context content identity unavailable")
        text = "\n\n".join(message.text_blocks)
        length = len(text)
        if message.text_metadata is not None:
            if owner is None:
                raise ContextBudgetError("deferred context owner unavailable")
            length, size, digest = message.text_metadata
            source = ContextSourceSpan(message.message_id, message.content_object_id, 0, length)

            def read(source=source):
                with (
                    owner.storage_provider.session(readonly=True) as session,
                    session.read_snapshot(),
                ):
                    return owner.read_source(session, source)

            text = ContextTextReference(length, size, digest, read)
        result.append(
            ContextUnit(
                uuid4().hex,
                text,
                message.role,
                (ContextSourceSpan(message.message_id, message.content_object_id, 0, length),),
                True,
                True,
            )
        )
    return tuple(result)


@dataclass(frozen=True, slots=True, repr=False)
class ConversationContextOwner:
    storage_provider: object
    principal: object
    claimed: object
    generation_id: str
    progress_sink: object | None = field(default=None, repr=False, compare=False)
    bound_run_id: str | None = field(default=None, kw_only=True)

    @property
    def conversation_id(self):
        return self.claimed.conversation_id

    def require_in_session(self, session, *, scope=None):
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )

        session.require_coherent_read()
        if require_personal_scope(session) != self.principal:
            raise ContextBudgetError("context principal changed")
        _require_owned(session, self.conversation_id, self.principal, "core.conversation")
        current = self.current_turn(session)
        if current is None or current.state.value in {"cancelled", "cancellation_requested"}:
            raise CompactionCancelled("context turn cancelled")
        if (
            current.state.value != "running"
            or current.command_origin != self.claimed.command_origin
            or current.execution_profile != self.claimed.execution_profile
            or current.selection != self.claimed.selection
            or current.claimed_generation_id != self.generation_id
            or current.accepted_event_id != self.claimed.accepted_event_id
        ):
            raise ContextBudgetError("context turn binding changed")
        record = session.presets.get(self.claimed.selection.preset_id)
        if record is None:
            record = session.agent_profile_presets.get(self.claimed.selection.preset_id)
        if (
            record is None
            or record.revision != self.claimed.selection.preset_revision
            or record.status.value != "active"
        ):
            raise ContextBudgetError("context Profile revision changed")
        return record

    @property
    def model_id(self):
        return self.claimed.selection.model_id

    @property
    def journal_parent(self):
        return {"turn_id": self.claimed.turn_id}

    def current_turn(self, session):
        if self.claimed.command_origin == "remote.channel":
            from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
                require_function_tool_turn,
            )
            from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
                require_private_turn_in_session,
            )

            rows = session.function_tool_turns.by_id(self.claimed.turn_id)
            return (
                None
                if rows is None
                else require_private_turn_in_session(session, require_function_tool_turn(rows))
            )
        return session.personal_turns.get(
            self.claimed.turn_id,
            principal_scope=self.principal,
            allowed_profiles=(self.claimed.execution_profile,),
        )

    def require_current(self):
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            return self.require_in_session(session)

    def read_source(self, session, source, *, scope=None):
        return read_context_source(self, session, source, scope=scope)

    def validate_source(self, session, scope, source):
        session.require_participants(scope)
        self.read_source(session, source, scope=scope)


def read_context_source(owner, session, source, *, scope=None):
    owner.require_in_session(session, scope=scope)
    from branespace.kernel.domain.model_context.persistence import CONTEXT_TOOL_SOURCE_BRANE

    brane = session.branes.get_brane(source.source_id)
    if brane is not None and brane.brane_type == CONTEXT_TOOL_SOURCE_BRANE:
        from .tool_retention import read_tool_source

        return read_tool_source(session, owner, source)
    parent = owned_message_parent(session, source.source_id)
    if parent is None or parent.id != owner.conversation_id:
        raise ContextBudgetError("context message is outside the owned conversation")
    _require_link(
        session,
        "core.conversation.has_message",
        (
            ("conversation", "brane", owner.conversation_id),
            ("message", "brane", source.source_id),
        ),
    )
    _require_link(
        session,
        "core.message.has_content_object",
        (
            ("message", "brane", source.source_id),
            ("content", "object", source.source_revision),
        ),
    )
    identity = ObjectId(source.source_revision)
    metadata = session.structured_content.inspect_reference(
        brane_id=source.source_id,
        schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        object_id=identity,
    )
    content = session.structured_content.read(
        brane_id=source.source_id,
        schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        object_id=identity,
        max_bytes=metadata.size_bytes,
    )
    if content is None:
        raise ContextBudgetError("context source changed")
    text = "\n\n".join(
        block["text"] for block in message_content_payload_from_bytes(content)["blocks"]
    )
    if source.end > len(text):
        raise ContextBudgetError("context source coverage changed")
    return text[source.start : source.end]


def source_from_turn_metadata(
    *, storage_provider, request, binding, progress_sink=None, run_id=None
):
    """Rejoin the canonical selection; the worker descriptor conveys no read authority."""
    from branespace.app.services.agents.sessions.context.history import materialize_turn_history
    from branespace.app.services.agents.sessions.context.turn_context import (
        conversation_context,
        turn_binding,
    )
    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )

    metadata = request.get("metadata", {})
    descriptor = metadata.get("branespace.conversation_context.v2")
    if descriptor is None:
        return None
    turn_metadata = metadata.get("branespace.conversation_turn.v1", {})
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        principal = require_personal_scope(session)
        turn = session.personal_turns.get(
            turn_metadata.get("turn_id"),
            principal_scope=principal,
            allowed_profiles=(binding["execution_profile"],),
        )
        if (
            turn is None
            or turn_binding(turn) != turn_metadata
            or any(
                getattr(turn.selection, name) != binding[name]
                for name in (
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                )
            )
        ):
            raise ContextBudgetError("canonical context turn changed")
        owner = ConversationContextOwner(
            storage_provider,
            principal,
            turn,
            turn.claimed_generation_id,
            progress_sink,
            bound_run_id=run_id,
        )
        owner.require_in_session(session)
        source, _ = materialize_turn_history(session, turn, principal, defer_bodies=True)
        if conversation_context(source) != descriptor:
            raise ContextBudgetError("canonical context selection changed")
        return replace(source, context_owner=owner)
