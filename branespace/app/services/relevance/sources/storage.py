"""Pinned personal Core source storage; shared namespaces need scoped service readers."""

from contextlib import contextmanager, nullcontext

from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.relevance.message_source import (
    MAX_MESSAGE_SOURCE_PAGE,
    MessageRelevanceSource,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.relevance.relevance_sources import RelevanceMessageSourceStore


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
    def __init__(
        self, *, session, expected_history=None, existing_snapshot=False, current_operation=None
    ):
        if session is None:
            raise CoreStorageUnavailable("Selected relevance storage is unavailable.")
        self.session = session
        self._current_operation = current_operation
        self._existing_snapshot = existing_snapshot
        with nullcontext() if existing_snapshot else session.read_snapshot():
            session.require_coherent_read()
            self.history = session.require_observed_history(
                session.admitted_history if expected_history is None else expected_history
            )
            self.principal = self._personal_scope()
        self._domain_records = None
        self.messages, self.feedback = session.relevance_messages, session.feedback
        self.transactions = session.transactions
        self.events, self.branes = session.events, session.branes
        self.conversations = session.conversations
        self.record_changes = session.domain_record_changes

    @property
    def domain_records(self):
        """Bind record storage only for a record consumer in its owned snapshot.

        This retains the scoped repository handle, not records or permissions.
        Every source snapshot still revalidates history and personal ownership.
        """
        if self._domain_records is None:
            self.session.require_coherent_read()
            self._domain_records = self.session.domain_records.for_private_scope(self.principal)
        return self._domain_records

    def _personal_scope(self):
        identity = (
            self.session.local_identity.read()
            if self._current_operation is None
            else self._current_operation.read().identity
        )
        if identity is None:
            raise CoreStorageUnavailable("Personal relevance source authority is unavailable.")
        # LocalIdentityStore.read already validates this exact private graph.
        return PrincipalScope(identity.principal_id, identity.private_space_id)

    def _require_current(self, scope=None):
        if scope is not None:
            self.session.require_participants(scope)
        self.session.require_observed_history(self.history)
        if self._personal_scope() != self.principal:
            raise CoreStorageUnavailable("Personal relevance source authority changed.")

    @contextmanager
    def snapshot(self):
        with nullcontext() if self._existing_snapshot else self.session.read_snapshot():
            self.session.require_coherent_read()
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

    def message_content_batch(self, selectors):
        """Read already authorized source selectors in this exact source snapshot."""
        from branespace.app.services.agents.conversations.messages.content import (
            message_content_batch,
        )

        self.session.require_coherent_read()
        return message_content_batch(self.session.structured_content, selectors)

    def require_owned_record(self, record_id):
        if self.session.ownership.get_owned(record_id, self.principal) is None:
            raise CoreStorageUnavailable("Personal relevance record is unavailable.")

    def current_message_rows(self, message_ids):
        """One bounded exact metadata set in this caller's original snapshot."""
        self.session.require_coherent_read()
        if (
            type(message_ids) is not tuple
            or len(message_ids) > MAX_MESSAGE_SOURCE_PAGE
            or any(type(identity) is not str or not identity for identity in message_ids)
        ):
            raise CoreStorageUnavailable("Personal relevance message selectors are invalid.")
        selected = tuple(dict.fromkeys(message_ids))
        if not selected:
            return {}
        batch = getattr(self.messages, "get_many", None)
        # Startup-provider admission is unchanged. The original source port
        # remains sufficient when an adapter has no bounded implementation yet.
        if getattr(batch, "__func__", None) is RelevanceMessageSourceStore.get_many:
            batch = None
        rows = (
            batch(selected)
            if callable(batch)
            else tuple(self.messages.get(key) for key in selected)
        )
        if (
            type(rows) is not tuple
            or len(rows) != len(selected)
            or any(
                row is not None
                and (type(row) is not MessageRelevanceSource or row.message_id != identity)
                for identity, row in zip(selected, rows, strict=True)
            )
        ):
            raise CoreStorageUnavailable(
                "Personal relevance message set differs from its selectors."
            )
        self.session.require_coherent_read()
        return dict(zip(selected, rows, strict=True))

    def require_message_material_authority(self, message, *, tombstone=False):
        self.require_messages_material_authority(
            (message,), cleanup_only=frozenset({message.message_id}) if tombstone else frozenset()
        )

    def require_messages_material_authority(self, messages, *, cleanup_only=frozenset()):
        """Share conversation facts within this batch, never across validation calls."""
        grouped = {}
        for message in messages:
            grouped.setdefault(message.conversation_id, []).append(message)
        for conversation_id, values in grouped.items():
            if self.conversations.get_private_session(conversation_id, self.principal) is not None:
                continue
            # ADR-143/173 retain exact content-free cleanup authority after removal.
            # A live item cannot borrow another message's cleanup permission.
            if any(value.message_id not in cleanup_only or value.eligible for value in values):
                raise CoreStorageUnavailable("Personal relevance message is unavailable.")
            deletion = self.session.deletions.get_owned(conversation_id, self.principal)
            if deletion is None:
                raise CoreStorageUnavailable("Personal relevance message is unavailable.")
            removed = self.events.get_event(deletion.deletion_event_id)
            for message in values:
                self._require_deleted_message_origin(message, deletion, removed)

    def _require_deleted_message_origin(self, message, deletion, removed):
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

    def current_record_rows(self, selectors):
        """Read each exact current record once within this caller-owned snapshot."""
        selected = tuple(dict.fromkeys(selectors))
        result = {}
        for start in range(0, len(selected), 100):
            chunk = selected[start : start + 100]
            rows = self.domain_records.get_many(chunk)
            if type(rows) is not tuple or len(rows) != len(chunk):
                raise CoreStorageUnavailable("Personal relevance record set is unavailable.")
            if any(
                row is not None
                and (
                    type(row) is not DomainRecordCurrentRow
                    or (row.declaring_plugin_id, row.record_type_id, row.record_id) != selector
                )
                for selector, row in zip(chunk, rows, strict=True)
            ):
                raise CoreStorageUnavailable("Personal relevance record selector differs.")
            result.update(zip(chunk, rows, strict=True))
        return result

    def require_owned_records(self, record_ids):
        """Prove this exact set in the caller's current snapshot; retain nothing."""
        identities = tuple(dict.fromkeys(record_ids))
        for start in range(0, len(identities), 100):
            selected = identities[start : start + 100]
            rows = self.session.ownership.get_owned_many(selected, self.principal)
            if (
                type(rows) is not tuple
                or len(rows) != len(selected)
                or any(
                    type(row) is not ResourceOwnership
                    or row.resource_id != identity
                    or (row.principal_id, row.private_space_id)
                    != (self.principal.principal_id, self.principal.private_space_id)
                    for identity, row in zip(selected, rows, strict=True)
                )
            ):
                raise CoreStorageUnavailable("Personal relevance record is unavailable.")


@contextmanager
def relevance_source_storage(
    *, provider: ConversationStorageProvider, readonly=False, expected_history=None
):
    provider = require_relevance_storage_provider(provider)
    with provider.session(readonly=readonly) as session:
        yield RelevanceSourceStorage(session=session, expected_history=expected_history)


@contextmanager
def relevance_source_read(*, provider: ConversationStorageProvider, expected_history=None):
    """One selected read owner; callers retain their exact source snapshot checks."""
    provider = require_relevance_storage_provider(provider)
    if expected_history is None:
        with relevance_source_storage(provider=provider, readonly=True) as source:
            session = source.session
            yield source
    else:
        with (
            provider.phase_session(readonly=True, expected_history=expected_history) as phase,
            phase.admitted_read() as (session, _),
        ):
            yield RelevanceSourceStorage(
                session=session, expected_history=expected_history, existing_snapshot=True
            )
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise CoreStorageUnavailable("Source read cleanup is unconfirmed.")
