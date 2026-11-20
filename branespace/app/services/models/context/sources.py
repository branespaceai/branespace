"""Private conversation custody for derived model context in the selected store."""

from contextlib import nullcontext
from dataclasses import dataclass, field, fields, replace
from inspect import getattr_static
from itertools import groupby
from types import MemberDescriptorType, MethodType
from uuid import NAMESPACE_URL, uuid5

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_BRANE_TYPE,
)
from branespace.app.services.agents.conversations.messages.storage import owned_message_parent
from branespace.app.services.agents.sessions.lifecycle import personal_storage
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
from branespace.kernel.domain.substrate.objects import MAX_CONTENT_BATCH_ITEM_BYTES, ObjectId

from . import journal as journal_module
from .journal import _require_owned
from .readback import _require_links

_OWNER_READERS = (personal_storage.require_personal_scope, _require_owned, journal_module._require_owned_typed)


@dataclass(frozen=True, slots=True, repr=False)
class _ConversationTextReader:
    owner: object
    source: ContextSourceSpan

    def __call__(self):
        with (
            self.owner.storage_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            return self.owner.read_source(session, self.source)


_CONVERSATION_TEXT_READ = _ConversationTextReader.__call__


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

            text = ContextTextReference(
                length, size, digest, _ConversationTextReader(owner, source)
            )
        result.append(
            ContextUnit(
                uuid5(
                    NAMESPACE_URL,
                    f"brane.context.source:{message.role}:{message.message_id}:"
                    f"{message.content_object_id}:0:{length}",
                ).hex,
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
    history_pin: object | None = field(default=None, kw_only=True, repr=False)
    prompt_observations: object | None = field(default=None, repr=False, compare=False, kw_only=True)

    @property
    def conversation_id(self):
        return self.claimed.conversation_id

    def require_in_session(self, session, *, scope=None):
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )

        session.require_coherent_read()
        if (type(self) is ConversationContextOwner
                and (require_personal_scope, _require_owned, journal_module._require_owned_typed) == _OWNER_READERS
                and type(self).current_turn is _CONVERSATION_CURRENT_TURN):
            from branespace.kernel.ports.models.currentness import ConversationContextRead

            acquire = getattr(session, "conversation_context_owner_facts", None)
            history = self.history_pin or getattr(session, "admitted_history", None)
            if callable(acquire) and history is not None:
                request = ConversationContextRead(history, self.principal, self.currentness_selector())
                facts = acquire(request)
                if facts is not NotImplemented:
                    return self.require_read_facts(request, facts)
        if require_personal_scope(session) != self.principal:
            raise ContextBudgetError("context principal changed")
        _require_owned(session, self.conversation_id, self.principal, "core.conversation")
        current = self.current_turn(session)
        self._require_turn(current)
        record = session.presets.get(self.claimed.selection.preset_id)
        if record is None:
            record = session.agent_profile_presets.get(self.claimed.selection.preset_id)
        return self._require_profile(record)

    def require_read_facts(self, request, facts):
        from branespace.kernel.ports.models.currentness import ConversationContextReadFacts

        if (type(facts) is not ConversationContextReadFacts or facts.request != request
                or request.principal != self.principal or request.owner != self.currentness_selector()
                or facts.owner.function_turn is not None):
            raise ContextBudgetError("context conversation selectors changed")
        _require_private_owner(self, facts.identity, facts.ownership, facts.conversation, facts.creation)
        self._require_turn(facts.owner.turn)
        return self._require_profile(facts.owner.profile)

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
    if type(facts) is not ContextCurrentnessFacts or (
        facts.request.owner != selector
        or facts.request.principal != owner.principal
        or facts.request.conversation_id != owner.conversation_id
        or facts.authority.request != facts.request.authority
    ):
        raise ContextBudgetError("context private ownership changed")
    _require_private_owner(owner, facts.authority.identity, facts.ownership, facts.conversation,
                           facts.conversation_creation)


def _require_private_owner(owner, identity, ownership, conversation, creation):
    from branespace.kernel.services.branes.identity_facts import require_brane_fact

    if (identity is None or (identity.principal_id, identity.private_space_id)
        != (owner.principal.principal_id, owner.principal.private_space_id)
        or ownership is None
        or (
            ownership.resource_id,
            ownership.principal_id,
            ownership.private_space_id,
        )
        != (owner.conversation_id, owner.principal.principal_id, owner.principal.private_space_id)
        or conversation is None
        or conversation.id != owner.conversation_id
    ):
        raise ContextBudgetError("context private ownership changed")
    require_brane_fact(
        conversation,
        creation,
        brane_type="core.conversation",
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
    _require_links(
        session,
        (
            (
                "core.conversation.has_message",
                (
                    ("conversation", "brane", owner.conversation_id),
                    ("message", "brane", source.source_id),
                ),
            ),
            (
                "core.message.has_content_object",
                (
                    ("message", "brane", source.source_id),
                    ("content", "object", source.source_revision),
                ),
            ),
        ),
    )
    return _read_message_body(session, source)


def _read_message_body(session, source):
    """Read exact bounded content after the caller proves its message graph."""
    return _read_message_content(session.structured_content, source)


def _read_message_content(store, source, *, decoded=None):
    identity = ObjectId(source.source_revision)
    values = dict(
        brane_id=source.source_id, schema_id=MESSAGE_CONTENT_SCHEMA_ID, object_id=identity
    )
    content = store.read(**values, max_bytes=MAX_CONTENT_BATCH_ITEM_BYTES)
    if content is None:
        metadata = store.inspect_reference(**values)
        content = store.read(**values, max_bytes=metadata.size_bytes)
    if content is None:
        raise ContextBudgetError("context source changed")
    return _slice_message_content(source, content, decoded)


def _slice_message_content(source, content, decoded):
    blocks = (
        tuple(block["text"] for block in message_content_payload_from_bytes(content)["blocks"])
        if decoded is None
        else decoded.blocks(content)
    )
    text = "\n\n".join(blocks)
    if source.end > len(text):
        raise ContextBudgetError("context source coverage changed")
    return text[source.start : source.end]


_MESSAGE_BODY_READER = _read_message_body
_MESSAGE_CONTENT_READER = _read_message_content


def _validate_message_source_graphs(
    owner, session, sources, messages, *, materialize=False, graph_facts=None, refresh=False, contents=None
):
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
        requests.extend(
            (
                RelationTargetWindow(
                    "brane", source.source_id, ("core.conversation.has_message",), 2
                ),
                RelationMatch("core.message.has_content_object", content),
            )
        )
        expected.append((parent, content))
    rows = (
        session.relations.read_matches(tuple(requests))
        if graph_facts is None
        else tuple(
            tuple(relation for relation, _ in group)
            for fact in graph_facts
            for group in (fact.parents, fact.contents)
        )
    )
    if len(rows) != len(requests) or any(len(row) != 1 for row in rows):
        raise ContextBudgetError("context source relation unavailable")
    relations = tuple(row[0] for row in rows)
    events = (
        session.events.get_events(
            tuple(relation.source_event_id for relation in relations)
            + tuple(message.source_event_id for message in messages)
        )
        if graph_facts is None
        else (
            tuple(
                event
                for fact in graph_facts
                for group in (fact.parents, fact.contents)
                for _, event in group
            )
            + tuple(fact.creation for fact in graph_facts)
        )
    )
    if len(events) != len(relations) + len(messages):
        raise ContextBudgetError("context source creation evidence incomplete")
    for index, (source, message, participants) in enumerate(
        zip(
            sources,
            messages,
            expected,
            strict=True,
        )
    ):
        if message.id != source.source_id:
            raise ContextBudgetError("context message identity changed")
        require_brane_fact(
            message, events[len(relations) + index], brane_type=CORE_MESSAGE_BRANE_TYPE
        )
        for offset, kind in enumerate(
            ("core.conversation.has_message", "core.message.has_content_object")
        ):
            position = 2 * index + offset
            require_relation_fact(
                relations[position],
                events[position],
                relation_type=kind,
                participants=participants[offset],
            )
    from branespace.app.services.agents.conversations.messages.content import (
        MessageContentDecode,
        message_content_batch,
    )

    if contents is not None:
        decoded = MessageContentDecode()
        return tuple(_slice_message_content(source, body, decoded)
                     for source, body in zip(sources, contents, strict=True))

    texts = []
    if _read_message_body is not _MESSAGE_BODY_READER:
        for source in sources:
            text = _read_message_body(session, source)
            if materialize:
                texts.append(text)
    else:
        selectors = tuple((source.source_id, source.source_revision) for source in sources)
        from branespace.app.services.agents.sessions.context.history import observed_history_bodies

        observed = getattr(owner, "prompt_observations", None)
        verified = (observed_history_bodies(session, observed, owner.conversation_id, selectors,
                                            store=session.structured_content, refresh=refresh)
                    if _read_message_content is _MESSAGE_CONTENT_READER else None)
        if verified is not None:
            for source in sources:
                _, blocks, metadata, _ = verified[source.source_id, source.source_revision]
                if source.end > metadata[0]:
                    raise ContextBudgetError("context source coverage changed")
                if materialize:
                    texts.append("\n\n".join(blocks)[source.start:source.end])
            return tuple(texts)
        with message_content_batch(session.structured_content, selectors) as store:
            decoded = MessageContentDecode()
            for source in sources:
                text = _read_message_content(store, source, decoded=decoded)
                if materialize:
                    texts.append(text)
    return tuple(texts)


_SOURCE_READER_IMPLEMENTATION = read_context_source
_MESSAGE_READER_IMPLEMENTATION = _read_message_source


def _message_graph_facts(session, sources, conversation_id, *, owner=None):
    acquire = getattr(session, "context_message_graphs", None)
    observed = getattr(owner, "prompt_observations", None)
    binding = (nullcontext() if observed is None or observed._closed
               else observed.bind_session(session))
    with binding:
        facts = (NotImplemented if not callable(acquire)
                 else acquire(sources, conversation_id=conversation_id))
    if facts is NotImplemented:
        return session.branes.get_branes(tuple(source.source_id for source in sources)), None
    from branespace.kernel.ports.models.currentness import ContextMessageGraphFacts

    if len(facts) != len(sources) or any(
        type(fact) is not ContextMessageGraphFacts for fact in facts
    ):
        raise ContextBudgetError("context source acquisition is invalid")
    return tuple(fact.message for fact in facts), facts


def _message_material(session, sources, owner):
    from branespace.kernel.ports.models.currentness import ContextMessageGraphFacts

    acquire = getattr(session, "context_message_material", None)
    if (callable(acquire) and _message_graph_facts is _MESSAGE_GRAPH_READER
            and _read_message_content is _MESSAGE_CONTENT_READER and _read_message_body is _MESSAGE_BODY_READER):
        found = acquire(sources, conversation_id=owner.conversation_id)
        if found is not NotImplemented:
            graphs, bodies = found
            if (
                len(graphs) != len(sources)
                or any(type(fact) is not ContextMessageGraphFacts for fact in graphs)
                or bodies is not None
                and (len(bodies) != len(sources) or any(type(body) is not bytes for body in bodies))
            ):
                raise ContextBudgetError("context source material differs from its request")
            return tuple(fact.message for fact in graphs), graphs, bodies
    messages, graphs = _message_graph_facts(session, sources, owner.conversation_id, owner=owner)
    return messages, graphs, None


_MESSAGE_GRAPH_READER = _message_graph_facts


def _history_owner_key(owner):
    """Only the fixed host reader may share one render's selected snapshot."""
    from branespace.app.services.agents.routing.context import (
        _ROUTING_HISTORY_METHODS,
        RoutingContextOwner,
    )

    if type(owner) is ConversationContextOwner:
        methods = (
            ("read_source", _CONVERSATION_SOURCE_READER),
            ("require_in_session", _CONVERSATION_PROFILE_AUTHORITY),
            ("current_turn", _CONVERSATION_CURRENT_TURN),
            ("_require_turn", _CONVERSATION_TURN_VALIDATOR),
            ("_require_profile", _CONVERSATION_PROFILE_VALIDATOR),
        )
    elif type(owner) is RoutingContextOwner:
        methods = _ROUTING_HISTORY_METHODS
    else:
        return None
    for name, original in methods:
        method = getattr(owner, name)
        if type(method) is not MethodType or method.__func__ is not original:
            return None
    selection = _source_selection_key(owner.storage_provider)
    if (
        selection is None
        or read_context_source is not _SOURCE_READER_IMPLEMENTATION
        or _read_message_source is not _MESSAGE_READER_IMPLEMENTATION
    ):
        return None
    return selection, tuple(id(getattr(owner, item.name)) for item in fields(owner))


def _closed_history_texts(owner, key, sources):
    from branespace.kernel.ports.models.currentness import (
        ConversationContextRead,
        ConversationSourceReadFacts,
    )

    from . import readback

    if (
        type(owner) is not ConversationContextOwner
        or readback._context_read_session is not readback._CONTEXT_READ_SESSION
        or (personal_storage.require_personal_scope, _require_owned, journal_module._require_owned_typed)
        != _OWNER_READERS
        or _read_message_content is not _MESSAGE_CONTENT_READER
        or _read_message_body is not _MESSAGE_BODY_READER
    ):
        return NotImplemented
    history = owner.history_pin or key[0][-2]
    acquire = getattr(owner.storage_provider, "conversation_source_read_facts", None)
    if not callable(acquire) or history is None:
        return NotImplemented
    request = ConversationContextRead(history, owner.principal, owner.currentness_selector())
    facts = acquire(request, sources)
    if facts is NotImplemented:
        return NotImplemented
    if (type(facts) is not ConversationSourceReadFacts
            or len(facts.graphs) != len(sources) or len(facts.contents) != len(sources)):
        raise ContextBudgetError("context source acquisition is invalid")
    owner.require_read_facts(request, facts.conversation)
    messages = tuple(fact.message for fact in facts.graphs)
    if any(message is None or message.brane_type != CORE_MESSAGE_BRANE_TYPE for message in messages):
        return NotImplemented
    return _validate_message_source_graphs(owner, None, sources, messages, materialize=True,
                                           graph_facts=facts.graphs, contents=facts.contents)


def history_texts(units, *, refresh=True):
    """Materialize one host render; no text or permission survives for reuse.

    Every source graph is proved. Their common owner facts belong to one
    admitted snapshot, not a new connection and admission per message.
    Sliced references, tool readers and supplied callbacks keep scalar custody.
    """
    if any(type(unit) is not ContextUnit for unit in units):
        return tuple(unit.materialized_text for unit in units)
    references = tuple(unit.text for unit in units if type(unit.text) is ContextTextReference)
    if (
        _ConversationTextReader.__call__ is not _CONVERSATION_TEXT_READ
        or not references
        or any(type(reference.reader) is not _ConversationTextReader for reference in references)
    ):
        return tuple(unit.materialized_text for unit in units)
    owner = references[0].reader.owner
    if any(reference.reader.owner is not owner for reference in references):
        return tuple(unit.materialized_text for unit in units)
    key = _history_owner_key(owner)
    if key is None:
        return tuple(unit.materialized_text for unit in units)
    sources = tuple(reference.reader.source for reference in references)
    texts = _closed_history_texts(owner, key, sources)
    if texts is NotImplemented:
        from .readback import _context_read_session

        with _context_read_session(owner.storage_provider) as session:
            checkpoint = session.transactions.phase_checkpoint(None)
            owner.require_in_session(session)
            messages, graph_facts, bodies = _message_material(session, sources, owner)
            texts = None
            if all(message is not None and message.brane_type == CORE_MESSAGE_BRANE_TYPE for message in messages):
                texts = _validate_message_source_graphs(
                    owner,
                    session,
                    sources,
                    messages,
                    materialize=True,
                    graph_facts=graph_facts,
                    refresh=refresh,
                    contents=bodies,
                )
            session.transactions.require_phase_unchanged(None, checkpoint)
    if _history_owner_key(owner) != key:
        raise ContextBudgetError("context history owner changed during rendering")
    if texts is None:
        return tuple(unit.materialized_text for unit in units)
    materialized = iter(texts)
    # Keep the reference's length, byte count and digest checks. No callback
    # or source reader runs after the selected snapshot has closed.
    result = []
    for unit in units:
        if type(unit.text) is str:
            result.append(unit.text)
        else:
            text = next(materialized)
            result.append(replace(unit.text, reader=lambda text=text: text).read())
    return tuple(result)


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
    if (
        type(history) not in (CoreHistoryAdmission, type(None))
        or type(revision) is not CoreStorageRevision
        or (history is not None and history.identity != revision.identity)
        or (binding is not None and history is not None and binding.admission != history)
    ):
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
    from branespace.app.services.agents.routing.context import RoutingContextOwner

    if type(owner) is RoutingContextOwner:
        return _routing_message_source_key(journal, sources, validator)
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
        or any(
            type(getattr(owner.claimed, key)) is not str
            for key in (
                "turn_id",
                "conversation_id",
                "command_origin",
                "execution_profile",
                "accepted_event_id",
            )
        )
        or any(
            type(getattr(owner.claimed.selection, key)) is not str
            for key in (
                "preset_id",
                "preset_revision",
                "preset_display_name",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        )
        or any(
            type(value) is not str
            for value in (
                owner.principal.principal_id,
                owner.principal.private_space_id,
                journal.principal.principal_id,
                journal.principal.private_space_id,
            )
        )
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
        if (
            type(source.source_id) is not str
            or not source.source_id
            or type(source.source_revision) is not str
            or not source.source_revision
            or type(source.start) is not int
            or type(source.end) is not int
            or source.start < 0
            or source.end <= source.start
        ):
            raise ContextBudgetError("context source coverage changed")
    return (
        selection,
        id(owner),
        id(owner.storage_provider),
        id(owner.principal),
        id(owner.claimed),
        id(owner.claimed.selection),
        id(journal.provider),
        id(journal.principal),
        owner.generation_id,
        owner.bound_run_id,
        journal.conversation_id,
        journal.operation_id,
        journal.actor_id,
        owner.principal.principal_id,
        owner.principal.private_space_id,
        tuple(
            getattr(owner.claimed, key)
            for key in (
                "turn_id",
                "conversation_id",
                "command_origin",
                "execution_profile",
                "accepted_event_id",
            )
        ),
        tuple(
            getattr(owner.claimed.selection, key)
            for key in (
                "preset_id",
                "preset_revision",
                "preset_display_name",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        ),
        tuple(
            (source.source_id, source.source_revision, source.start, source.end)
            for source in sources
        ),
    )


def _routing_message_source_key(journal, sources, validator):
    from branespace.app.services.agents.routing.context import (
        _ROUTING_BINDING_METHODS,
        _ROUTING_SOURCE_VALIDATOR,
        RouterBinding,
    )
    from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
        capture_validated_metadata,
    )

    owner = validator.__self__
    if (
        validator.__func__ is not _ROUTING_SOURCE_VALIDATOR
        or type(owner.binding) is not RouterBinding
        or any(
            getattr(RouterBinding, name) is not method for name, method in _ROUTING_BINDING_METHODS
        )
        or type(owner.principal) is not PrincipalScope
        or type(journal.principal) is not PrincipalScope
        or owner.storage_provider is not journal.provider
        or owner.principal != journal.principal
        or owner.conversation_id != journal.conversation_id
        or any(
            type(value) is not str
            for value in (
                owner.conversation_id,
                owner.attempt_id,
                owner.generation_id,
                journal.operation_id,
                owner.principal.principal_id,
                owner.principal.private_space_id,
            )
        )
        or type(journal.actor_id) not in (str, type(None))
    ):
        return None
    method = owner.validate_source
    if type(method) is not MethodType or method.__func__ is not _ROUTING_SOURCE_VALIDATOR:
        return None
    key = _history_owner_key(owner)
    if key is None or any(type(source) is not ContextSourceSpan for source in sources):
        return None
    for source in sources:
        source.__post_init__()
    return (
        key[0],
        key[1],
        id(owner),
        id(journal.principal),
        journal.operation_id,
        journal.actor_id,
        owner.principal.principal_id,
        owner.principal.private_space_id,
        capture_validated_metadata(owner.profile),
        capture_validated_metadata(owner.binding.plugin_settings),
        tuple(
            (source.source_id, source.source_revision, source.start, source.end)
            for source in sources
        ),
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
    if before.revision != expected_revision or (
        expected_history is not None and before.history != expected_history
    ):
        raise ContextBudgetError("context source observation changed its selected storage")
    # Preserve denial before even source-kind metadata is acquired. The raw
    # brane type chooses eligibility; canonical message validation still proves
    # the type/creation/parent before any body is read.
    owner.require_in_session(session, scope=scope)
    messages, graph_facts, bodies = _message_material(session, sources, owner)
    if len(messages) != len(sources) or any(brane is None for brane in messages):
        raise ContextBudgetError("context source is unavailable")
    if any(brane.brane_type != CORE_MESSAGE_BRANE_TYPE for brane in messages):
        # A tool result must not push every preceding history message back to
        # scalar reads. End this classification observation, then validate each
        # contiguous message group in a fresh observation. No acquired fact or
        # authority answer crosses a tool/custom callback.
        transactions.require_phase_unchanged(scope, checkpoint)
        session.require_participants(scope)
        if _message_source_owner_key(journal, sources, validator) != key:
            raise ContextBudgetError("context source owner changed during classification")
        from branespace.kernel.domain.model_context.persistence import CONTEXT_TOOL_SOURCE_BRANE

        if any(
            brane.brane_type not in {CORE_MESSAGE_BRANE_TYPE, CONTEXT_TOOL_SOURCE_BRANE}
            for brane in messages
        ):
            return False
        groups = groupby(
            zip(sources, messages, strict=True),
            key=lambda pair: pair[1].brane_type == CORE_MESSAGE_BRANE_TYPE,
        )
        for is_message, group in groups:
            selected = tuple(source for source, _ in group)
            if not is_message or not try_validate_message_sources(
                journal, session, scope, selected, validator
            ):
                for source in selected:
                    validator(session, scope, source)
            transactions.require_phase_unchanged(scope, checkpoint)
            if _message_source_owner_key(journal, sources, validator) != key:
                raise ContextBudgetError("context source owner changed during validation")
        return True
    _validate_message_source_graphs(
        owner, session, sources, tuple(messages), graph_facts=graph_facts, contents=bodies
    )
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
