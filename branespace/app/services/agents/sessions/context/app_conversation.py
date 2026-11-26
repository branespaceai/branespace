"""Private conversation creation and immutable ownership for one presenter document."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_RENAME_COMMAND,
    SESSION_TITLE_MAX_CHARACTERS,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
    require_personal_session_creation,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_owned_conversation_in_transaction,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    MAX_SESSION_TITLE_BYTES,
    validate_session_title,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.substrate.events import EventReadWindow

_SOURCE = "core.conversation.app_window"
_OPEN = "core.conversation.app_window.opened.v1"
_CLOSED = "core.conversation.app_window.closed.v1"


class WorkspaceConversationMismatch(ValueError):
    """The requested chat does not belong to this live document."""


def _digest(value):
    return sha256(canonical_json_bytes(value)).hexdigest()


def _title(app, label):
    # The Shell limits UTF-16 units, while storage limits UTF-8 bytes.
    def units(text):
        return len(text.encode("utf-16-le")) // 2

    def shorten(text, chars, size):
        if units(text) <= chars and len(text.encode()) <= size:
            return text
        prefix = text.encode("utf-16-le")[: (chars - 1) * 2].decode("utf-16-le", errors="ignore")
        prefix = prefix.encode()[: size - 3].decode("utf-8", errors="ignore")
        return prefix.rstrip() + "…"

    app, label = app.strip(), label.strip()
    separator = " · "
    size = MAX_SESSION_TITLE_BYTES - len(separator.encode())
    chars = SESSION_TITLE_MAX_CHARACTERS - len(separator)
    app = shorten(
        app, max(chars // 2, chars - units(label)), max(size // 2, size - len(label.encode()))
    )
    label = shorten(label, chars - units(app), size - len(app.encode()))
    return validate_session_title(app + separator + label)


@dataclass(frozen=True, slots=True)
class AppConversationOwner:
    window: str
    epoch: int
    document_digest: str

    @classmethod
    def for_document(cls, surface, document):
        window = _digest(
            [
                surface["authority_scope"],
                surface["shell_origin"],
                surface["presenter_session_id"],
                document["mount"],
            ]
        )
        return cls(window, document["epoch"], _digest(document))

    @property
    def source_id(self):
        return _digest([self.window, self.epoch])

    def _ownership(self, session):
        opened, retired = session.events.read_event_windows(
            tuple(
                EventReadWindow((kind,), 1, source_id=self.source_id) for kind in (_OPEN, _CLOSED)
            )
        )
        if not opened:
            if retired:
                raise WorkspaceConversationMismatch()
            return None, False
        conversation = opened[0].payload["conversation_id"]
        if any(
            event.source != _SOURCE
            or event.actor_id != AGENT_SESSION_ACTOR_ID
            or event.payload.get("document_digest") != self.document_digest
            or event.payload.get("conversation_id") != conversation
            for event in (*opened, *retired)
        ):
            raise WorkspaceConversationMismatch()
        return conversation, bool(retired)

    def conversation(self, session):
        conversation, retired = self._ownership(session)
        if retired:
            raise WorkspaceConversationMismatch()
        return conversation

    def require(self, session, conversation):
        if self.conversation(session) != conversation:
            raise WorkspaceConversationMismatch()

    def _record(self, session, scope, kind, conversation):
        session.events.append_in_current_transaction(
            scope=scope,
            event_type=kind,
            source=_SOURCE,
            actor_id=AGENT_SESSION_ACTOR_ID,
            payload={
                "schema_version": 1,
                "source_id": self.source_id,
                "conversation_id": conversation,
                "document_digest": self.document_digest,
            },
        )

    def retire(self, session, scope, conversation):
        owned, retired = self._ownership(session)
        if owned != conversation:
            raise WorkspaceConversationMismatch()
        if not retired:
            self._record(session, scope, _CLOSED, conversation)

    def open(self, session, scope, *, authority_scope, app, label):
        principal = require_personal_scope(session)
        conversation = self.conversation(session)
        if conversation is not None:
            record = session.conversations.get_private_session(conversation, principal)
            if record is None or record.archived:
                raise WorkspaceConversationMismatch()
        else:
            require_personal_session_creation(origin="local.http", actor_id=AGENT_SESSION_ACTOR_ID)
            command = dict(
                session=session,
                transaction_scope=scope,
                principal_scope=principal,
                clock=lambda: datetime.now(UTC),
                origin="local.http",
                actor_id=AGENT_SESSION_ACTOR_ID,
                authority_scope=f"{authority_scope}|workspace-document",
                idempotency_key=self.source_id,
            )
            created, duplicate = create_owned_conversation_in_transaction(**command)
            if duplicate:
                # The owner and the create receipt commit together.
                self.require(session, created.conversation_id)
                record = created
            else:
                record, _ = mutate_owned_conversation_in_transaction(
                    **command,
                    conversation_id=created.conversation_id,
                    title=_title(app, label),
                    archived=None,
                    command_name=AGENT_SESSION_RENAME_COMMAND,
                    event_type=AGENT_SESSION_RENAMED_EVENT_TYPE,
                )
                self._record(session, scope, _OPEN, record.conversation_id)
        return {"session_id": record.conversation_id, "title": record.title_override}
