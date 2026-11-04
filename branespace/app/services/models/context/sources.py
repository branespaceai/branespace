"""Private conversation custody for derived model context in the selected store."""

from dataclasses import dataclass, field, replace
from inspect import getattr_static
from types import MemberDescriptorType, MethodType
from uuid import uuid4

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_BRANE_TYPE,
)
from branespace.app.services.agents.conversations.messages.storage import owned_message_parent
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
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
from .readback import _require_links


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
    profile_record: object = field(kw_only=True)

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
        self._require_turn(current)
        record = session.presets.get(self.claimed.selection.preset_id)
        if record is None:
            record = session.agent_profile_presets.get(self.claimed.selection.preset_id)
        return self._require_profile(record)

    def _require_turn(self, current):
        if current is None or current.state.value in {"cancelled", "cancellation_requested"}:
            raise CompactionCancelled("context turn cancelled")
        if (
            current.turn_id != self.claimed.turn_id
            or current.conversation_id != self.conversation_id
            or current.state.value != "running"
            or current.command_origin != self.claimed.command_origin
            or current.execution_profile != self.claimed.execution_profile
            or current.selection != self.claimed.selection
            or current.claimed_generation_id != self.generation_id
            or current.accepted_event_id != self.claimed.accepted_event_id
        ):
            raise ContextBudgetError("context turn binding changed")

    def _require_profile(self, record):
        if (
            record is None
            or record.preset_id != self.claimed.selection.preset_id
            or record.revision != self.claimed.selection.preset_revision
            or record.status.value != "active"
        ):
            raise ContextBudgetError("context Profile revision changed")
        return record

    def compaction_record(self):
        """Captured selection data; current authority belongs to the effect owner."""
        return self._require_profile(self.profile_record)

    def currentness_selector(self):
        from branespace.kernel.ports.models.currentness import ConversationContextSelector

        return ConversationContextSelector(self.claimed, self.generation_id)

    def require_closed_facts(self, facts):
        from branespace.kernel.ports.models.currentness import ConversationContextFacts

        _require_context_owner_facts(self, facts, self.currentness_selector())
        if type(facts.owner) is not ConversationContextFacts:
            raise ContextBudgetError("context owner facts changed")
        current = facts.owner.turn
        if self.claimed.command_origin == "remote.channel":
            from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
                require_function_tool_turn,
            )

            rows = facts.owner.function_turn
            if rows is None or require_function_tool_turn(rows) != current:
                raise ContextBudgetError("context private turn changed")
        elif facts.owner.function_turn is not None:
            raise ContextBudgetError("context turn origin changed")
        self._require_turn(current)
        return self._require_profile(facts.owner.profile)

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
        with (
            self.storage_provider.phase_session(readonly=True) as phase,
            phase.admitted_read() as (session, _),
        ):
            return self.require_in_session(session)

    def read_source(self, session, source, *, scope=None):
        return read_context_source(self, session, source, scope=scope)

    def validate_source(self, session, scope, source):
        session.require_participants(scope)
        self.read_source(session, source, scope=scope)


_CONVERSATION_PROFILE_AUTHORITY = ConversationContextOwner.require_in_session
_CONVERSATION_CURRENT_TURN = ConversationContextOwner.current_turn
_CONVERSATION_SOURCE_READER = ConversationContextOwner.read_source
_CONVERSATION_SOURCE_VALIDATOR = ConversationContextOwner.validate_source
_CONVERSATION_TURN_VALIDATOR = ConversationContextOwner._require_turn
_CONVERSATION_PROFILE_VALIDATOR = ConversationContextOwner._require_profile


def _require_context_owner_facts(owner, facts, selector):
    """Pure private-conversation proof shared by the existing two context owners."""
    from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts
    from branespace.kernel.services.branes.identity_facts import require_brane_fact

    if type(facts) is not ContextCurrentnessFacts or (
        facts.request.owner != selector
        or facts.request.principal != owner.principal
        or facts.request.conversation_id != owner.conversation_id
        or facts.authority.request != facts.request.authority
        or facts.authority.identity is None
        or (facts.authority.identity.principal_id, facts.authority.identity.private_space_id)
        != (owner.principal.principal_id, owner.principal.private_space_id)
        or facts.ownership is None
        or (facts.ownership.resource_id, facts.ownership.principal_id, facts.ownership.private_space_id)
        != (owner.conversation_id, owner.principal.principal_id, owner.principal.private_space_id)
        or facts.conversation is None or facts.conversation.id != owner.conversation_id
    ):
        raise ContextBudgetError("context private ownership changed")
    require_brane_fact(
        facts.conversation, facts.conversation_creation, brane_type="core.conversation",
    )


def read_context_source(owner, session, source, *, scope=None):
    owner.require_in_session(session, scope=scope)
    from branespace.kernel.domain.model_context.persistence import CONTEXT_TOOL_SOURCE_BRANE

    brane = session.branes.get_brane(source.source_id)
    if brane is not None and brane.brane_type == CONTEXT_TOOL_SOURCE_BRANE:
        from .tool_retention import read_tool_source

        return read_tool_source(session, owner, source)
    return _read_message_source(owner, session, source)


def _read_message_source(owner, session, source):
    parent = owned_message_parent(session, source.source_id)
    if parent is None or parent.id != owner.conversation_id:
        raise ContextBudgetError("context message is outside the owned conversation")
    _require_links(session, (
        ("core.conversation.has_message", (
            ("conversation", "brane", owner.conversation_id),
            ("message", "brane", source.source_id),
        )),
        ("core.message.has_content_object", (
            ("message", "brane", source.source_id),
            ("content", "object", source.source_revision),
        )),
    ))
    return _read_message_body(session, source)


def _read_message_body(session, source):
    """Read exact bounded content after the caller proves its message graph."""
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


def _validate_message_source_graphs(owner, session, sources, messages):
    """Acquire source-specific raw graph facts within the original pure loop.

    The parent window preserves alternate-parent detection. The content match
    preserves the point reader's earliest exact match, including duplicates.
    Both set ports perform their own bounded native chunking.
    """
    from branespace.kernel.domain.substrate.branes import RelationParticipant
    from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow
    from branespace.kernel.services.branes.identity_facts import (
        require_brane_fact,
        require_relation_fact,
    )

    requests, expected = [], []
    for source in sources:
        parent = (
            RelationParticipant("conversation", "brane", owner.conversation_id, 1),
            RelationParticipant("message", "brane", source.source_id, 2),
        )
        content = (
            RelationParticipant("message", "brane", source.source_id, 1),
            RelationParticipant("content", "object", source.source_revision, 2),
        )
        requests.extend((
            RelationTargetWindow("brane", source.source_id, ("core.conversation.has_message",), 2),
            RelationMatch("core.message.has_content_object", content),
        ))
        expected.append((parent, content))
    rows = session.relations.read_matches(tuple(requests))
    if len(rows) != len(requests) or any(len(row) != 1 for row in rows):
        raise ContextBudgetError("context source relation unavailable")
    relations = tuple(row[0] for row in rows)
    events = session.events.get_events(tuple(
        relation.source_event_id for relation in relations
    ) + tuple(message.source_event_id for message in messages))
    if len(events) != len(relations) + len(messages):
        raise ContextBudgetError("context source creation evidence incomplete")
    for index, (source, message, participants) in enumerate(zip(
        sources, messages, expected, strict=True,
    )):
        if message.id != source.source_id:
            raise ContextBudgetError("context message identity changed")
        require_brane_fact(message, events[len(relations) + index], brane_type=CORE_MESSAGE_BRANE_TYPE)
        for offset, kind in enumerate(("core.conversation.has_message", "core.message.has_content_object")):
            position = 2 * index + offset
            require_relation_fact(relations[position], events[position],
                                  relation_type=kind, participants=participants[offset])
        _read_message_body(session, source)


_SOURCE_READER_IMPLEMENTATION = read_context_source
_MESSAGE_READER_IMPLEMENTATION = _read_message_source


def _source_selection_key(provider):
    """Recognize captured inert selection; unknown wrappers retain scalar reads."""
    from branespace.app.runtime.storage.managed_history import HistoryBoundStorage
    from branespace.bootstrap.storage.history import CoreHistoryBinding
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision

    binding = None
    if type(provider) is HistoryBoundStorage:
        binding = provider.binding
        if type(binding) is not CoreHistoryBinding:
            return None
        native = provider.native
    else:
        native = provider
    values = []
    for name in ("expected_history", "expected_revision"):
        descriptor = getattr_static(native, name, None)
        # Native selected providers own these frozen dataclass slots. Do not
        # evaluate a supplied property or wrapper callback while classifying.
        if type(descriptor) is not MemberDescriptorType:
            return None
        values.append(descriptor.__get__(native, type(native)))
    history, revision = values
    if (type(history) not in (CoreHistoryAdmission, type(None))
            or type(revision) is not CoreStorageRevision
            or (history is not None and history.identity != revision.identity)
            or (binding is not None and history is not None and binding.admission != history)):
        return None
    expected_history = history if binding is None else binding.admission
    if expected_history is not None and expected_history.identity != revision.identity:
        return None
    return id(native), id(binding), id(history), id(revision), expected_history, revision


def _message_source_owner_key(journal, sources, validator):
    from .journal import ContextJournal

    if type(journal) is not ContextJournal:
        return None
    if type(validator) is not MethodType or type(sources) is not tuple or len(sources) < 2:
        return None
    owner = validator.__self__
    if (
        type(owner) is not ConversationContextOwner
        or type(owner.claimed) is not AgentSessionTurnRecord
        or type(owner.claimed.selection) is not AgentSessionTurnSelection
        or type(owner.principal) is not PrincipalScope
        or type(journal.principal) is not PrincipalScope
        or type(owner.generation_id) is not str
        or type(owner.bound_run_id) not in (str, type(None))
        or type(journal.conversation_id) is not str
        or type(journal.operation_id) is not str
        or type(journal.actor_id) not in (str, type(None))
        or any(type(getattr(owner.claimed, key)) is not str for key in (
            "turn_id", "conversation_id", "command_origin", "execution_profile", "accepted_event_id",
        ))
        or any(type(getattr(owner.claimed.selection, key)) is not str for key in (
            "preset_id", "preset_revision", "preset_display_name", "agent_provider_id",
            "agent_provider_plugin_id", "model_provider_id", "model_provider_plugin_id", "model_id",
        ))
        or any(type(value) is not str for value in (
            owner.principal.principal_id, owner.principal.private_space_id,
            journal.principal.principal_id, journal.principal.private_space_id,
        ))
    ):
        return None
    selection = _source_selection_key(journal.provider)
    if selection is None:
        return None
    if (
        validator.__func__ is not _CONVERSATION_SOURCE_VALIDATOR
        or owner.storage_provider is not journal.provider
        or owner.principal != journal.principal
        or owner.conversation_id != journal.conversation_id
        or owner.claimed.command_origin == "remote.channel"
        or read_context_source is not _SOURCE_READER_IMPLEMENTATION
        or _read_message_source is not _MESSAGE_READER_IMPLEMENTATION
    ):
        return None
    for name, implementation in (
        ("read_source", _CONVERSATION_SOURCE_READER),
        ("validate_source", _CONVERSATION_SOURCE_VALIDATOR),
        ("require_in_session", _CONVERSATION_PROFILE_AUTHORITY),
        ("current_turn", _CONVERSATION_CURRENT_TURN),
        ("_require_turn", _CONVERSATION_TURN_VALIDATOR),
        ("_require_profile", _CONVERSATION_PROFILE_VALIDATOR),
    ):
        method = getattr(owner, name)
        if type(method) is not MethodType or method.__func__ is not implementation:
            return None
    for source in sources:
        if type(source) is not ContextSourceSpan:
            return None
        if (type(source.source_id) is not str or not source.source_id
                or type(source.source_revision) is not str or not source.source_revision
                or type(source.start) is not int or type(source.end) is not int
                or source.start < 0 or source.end <= source.start):
            raise ContextBudgetError("context source coverage changed")
    return (
        selection,
        id(owner), id(owner.storage_provider), id(owner.principal), id(owner.claimed),
        id(owner.claimed.selection), id(journal.provider), id(journal.principal),
        owner.generation_id, owner.bound_run_id, journal.conversation_id,
        journal.operation_id, journal.actor_id,
        owner.principal.principal_id, owner.principal.private_space_id,
        tuple(getattr(owner.claimed, key) for key in (
            "turn_id", "conversation_id", "command_origin", "execution_profile", "accepted_event_id",
        )),
        tuple(getattr(owner.claimed.selection, key) for key in (
            "preset_id", "preset_revision", "preset_display_name", "agent_provider_id",
            "agent_provider_plugin_id", "model_provider_id", "model_provider_plugin_id", "model_id",
        )),
        tuple((source.source_id, source.source_revision, source.start, source.end) for source in sources),
    )


def try_validate_message_sources(journal, session, scope, sources, validator):
    """Share common facts only inside one exact local-message source loop.

    No result survives this call. Publication writes, deferred text and supplied
    callbacks remain outside this block. Unknown owners keep the scalar path.
    """
    key = _message_source_owner_key(journal, sources, validator)
    if key is None:
        return False
    owner = validator.__self__

    from branespace.kernel.ports.substrate.transactions import CoreWriterReadObservation

    session.require_participants(scope)
    transactions = session.transactions
    checkpoint = transactions.phase_checkpoint(scope)
    before = session.observe_core_writer_reads(scope=scope)
    if type(before) is not CoreWriterReadObservation:
        raise ContextBudgetError("context source observation is unavailable")
    before.__post_init__()
    *_, expected_history, expected_revision = key[0]
    if (before.revision != expected_revision
            or (expected_history is not None and before.history != expected_history)):
        raise ContextBudgetError("context source observation changed its selected storage")
    # Preserve denial before even source-kind metadata is acquired. The raw
    # brane type chooses eligibility; canonical message validation still proves
    # the type/creation/parent before any body is read.
    owner.require_in_session(session, scope=scope)
    messages = []
    for source in sources:
        brane = session.branes.get_brane(source.source_id)
        if brane is None:
            raise ContextBudgetError("context source is unavailable")
        if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
            # Discard all provisional facts. No common fact crosses into the
            # generic/tool callback path, so it need not share this clock cut.
            transactions.require_phase_unchanged(scope, checkpoint)
            session.require_participants(scope)
            if _message_source_owner_key(journal, sources, validator) != key:
                raise ContextBudgetError("context source owner changed during classification")
            return False
        messages.append(brane)
    _validate_message_source_graphs(owner, session, sources, tuple(messages))
    after = session.observe_core_writer_reads(scope=scope)
    transactions.require_phase_unchanged(scope, checkpoint)
    session.require_participants(scope)
    if _message_source_owner_key(journal, sources, validator) != key:
        raise ContextBudgetError("context source owner changed during validation")
    if type(after) is not CoreWriterReadObservation or after != before:
        raise ContextBudgetError("context source facts changed during validation")
    return True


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
            profile_record=None,
        )
        owner = replace(owner, profile_record=owner.require_in_session(session))
        source, _ = materialize_turn_history(session, turn, principal, defer_bodies=True)
        if conversation_context(source) != descriptor:
            raise ContextBudgetError("canonical context selection changed")
        return replace(source, context_owner=owner)
