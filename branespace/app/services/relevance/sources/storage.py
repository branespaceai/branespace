"""Pinned personal Core source storage; shared namespaces need scoped service readers."""

from contextlib import contextmanager, nullcontext

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


def runtime_relevance_storage_binding(
    mounted_runtime, home, *, provider=None, expected_history=None
):
    """Retain the exact storage publication that admitted this runtime."""
    publication = mounted_runtime.loading_result._publication_metadata
    if publication is None or (
        type(publication.history) is not CoreHistoryAdmission
        or publication.home != home
        or (provider is not None and provider is not publication.storage_provider)
        or (expected_history is not None and expected_history != publication.history)
    ):
        raise CoreStorageUnavailable("Relevance runtime storage binding is unavailable.")
    return require_relevance_storage_provider(publication.storage_provider), publication.history


def require_relevance_storage_provider(
    provider: ConversationStorageProvider,
) -> ConversationStorageProvider:
    """Require the interface supplied by composition; never discover a database."""
    if provider is None:
        raise TypeError("relevance source access requires a storage provider")
    return provider


class RelevanceSourceStorage:
    def __init__(self, *, session, expected_history=None, existing_snapshot=False):
        if session is None:
            raise CoreStorageUnavailable("Selected relevance storage is unavailable.")
        self.session = session
        with nullcontext() if existing_snapshot else session.read_snapshot():
            session.require_coherent_read()
            self.history = session.history.require_current(
                session.admitted_history if expected_history is None else expected_history
            )
            self.principal = self._personal_scope()
        self.messages, self.feedback = session.relevance_messages, session.feedback
        self.transactions = session.transactions
        self.events, self.branes = session.events, session.branes
        self.conversations = session.conversations
        self.domain_records = session.domain_records.for_private_scope(self.principal)
        self.record_changes = session.domain_record_changes

    def _personal_scope(self):
        identity = self.session.local_identity.read()
        if identity is None:
            raise CoreStorageUnavailable("Personal relevance source authority is unavailable.")
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        self.session.ownership.require_private_scope(scope)
        return scope

    def _require_current(self, scope=None):
        if scope is not None:
            self.session.require_participants(scope)
        self.session.history.require_current(self.history, scope=scope)
        if self._personal_scope() != self.principal:
            raise CoreStorageUnavailable("Personal relevance source authority changed.")

    @contextmanager
    def snapshot(self):
        with self.session.read_snapshot():
            self._require_current()
            yield
            self._require_current()

    def transaction(self):
        return self._transaction(self.session.transaction)

    def admission_transaction(self):
        return self._transaction(self.session.admission_transaction)

    @contextmanager
    def _transaction(self, opener):
        with opener() as scope:
            self._require_current(scope)
            yield scope
            self._require_current(scope)

    def require_owned_conversation(self, conversation_id):
        if self.conversations.get_private_session(conversation_id, self.principal) is None:
            raise CoreStorageUnavailable("Personal relevance conversation is unavailable.")

    def require_owned_record(self, record_id):
        if self.session.ownership.get_owned(record_id, self.principal) is None:
            raise CoreStorageUnavailable("Personal relevance record is unavailable.")

    def require_message_material_authority(self, message, *, tombstone=False):
        if (
            self.conversations.get_private_session(message.conversation_id, self.principal)
            is not None
        ):
            return
        # ADR-143/173 retain exact content-free cleanup authority after removal.
        # This cannot authorize reading or embedding the deleted message body.
        deletion = (
            self.session.deletions.get_owned(message.conversation_id, self.principal)
            if tombstone and not message.eligible
            else None
        )
        if deletion is None:
            raise CoreStorageUnavailable("Personal relevance message is unavailable.")
        removed = self.events.get_event(deletion.deletion_event_id)
        created = self.events.get_event_at_sequence(message.source_event_sequence)
        prefix, kind = (
            ("submitted", "accepted") if message.role == "user" else ("output", "completed")
        )
        if (
            message.role not in {"user", "assistant"}
            or created is None
            or removed is None
            or created.source != "kernel.conversation.runtime"
            or created.event_type != "kernel.conversation.turn." + kind
            or created.payload.get("conversation_id") != message.conversation_id
            or created.payload.get("turn_id") != message.turn_id
            or created.payload.get(prefix + "_message_id") != message.message_id
            or created.payload.get(prefix + "_content_object_id") != message.content_object_id
            or not created.sequence < removed.sequence
            or removed.sequence != message.changed_event_sequence
        ):
            raise CoreStorageUnavailable("Deleted message cleanup authority is unavailable.")


@contextmanager
def relevance_source_storage(
    *, provider: ConversationStorageProvider, readonly=False, expected_history=None
):
    provider = require_relevance_storage_provider(provider)
    with provider.session(readonly=readonly) as session:
        yield RelevanceSourceStorage(session=session, expected_history=expected_history)
