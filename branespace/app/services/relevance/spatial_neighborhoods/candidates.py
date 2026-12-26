"""Private spatial reads bound to the storage supplied by composition."""

from contextlib import contextmanager

from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.spatial_candidates import (
    SpatialSemanticCandidateStoreError,
    SpatialSemanticFocusPageValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionError


class SpatialCandidateAccess:
    def __init__(self, *, home, provider, runtime_snapshot=None):
        if provider is None:
            raise TypeError("Spatial queries require a supplied storage provider.")
        self.provider, self.home = provider, home
        self._history, self._principal = None, None
        publication = None if runtime_snapshot is None else runtime_snapshot._publication_metadata
        if publication is not None:
            if publication.home != home or publication.storage_provider is not provider:
                raise CoreStorageUnavailable("Spatial runtime storage binding is unavailable.")
            self._history = publication.history

    @classmethod
    def for_runtime(cls, home, provider, runtime):
        from branespace.app.services.extensions.runtime import MountedPluginRuntime

        snapshot = runtime.loading_result if type(runtime) is MountedPluginRuntime else runtime
        return cls(home=home, provider=provider, runtime_snapshot=snapshot)

    @property
    def history(self):
        if self._history is None:
            raise SpatialSemanticCandidateStoreError("Spatial source history is unavailable.")
        return self._history

    def read_for_home(self, *, app_home, focus_session_id, focus_turn_id):
        if app_home != self.home:
            raise SpatialSemanticCandidateStoreError("Spatial source home changed.")
        return self.read(focus_session_id=focus_session_id, focus_turn_id=focus_turn_id)

    def revision(self, *, app_home):
        from branespace.app.services.agents.sessions.projections.corpus_revision import (
            agent_session_corpus_revision_details,
        )

        if app_home != self.home:
            raise SpatialSemanticCandidateStoreError("Spatial source home changed.")
        with self._session() as (session, _):
            return agent_session_corpus_revision_details(session.conversations)[0]

    def read_focus_page(self, *, app_home, focus_session_id, **coordinates):
        if app_home != self.home:
            raise SpatialSemanticCandidateStoreError("Spatial source home changed.")
        with self._session() as (session, principal):
            if session.conversations.get_private_session(focus_session_id, principal) is None:
                return None
            page = session.spatial_candidates.read_private_focus_page(
                principal_scope=principal, focus_session_id=focus_session_id, **coordinates
            )
            if page is not None:
                for record in page.records:
                    _require_message_facts(session, record)
            return page

    @contextmanager
    def _session(self):
        try:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                session.require_coherent_read()
                current = session.history.require_current(self._history)
                identity = session.local_identity.read()
                if identity is None:
                    raise CoreStorageUnavailable("Personal spatial identity is unavailable.")
                principal = PrincipalScope(identity.principal_id, identity.private_space_id)
                session.ownership.require_private_scope(principal)
                if self._principal is not None and principal != self._principal:
                    raise CoreStorageUnavailable("Personal spatial identity changed.")
                self._history, self._principal = current, principal
                yield session, principal
        except SpatialSemanticFocusPageValidationError:
            raise
        except (
            ConversationStorageError,
            CoreStorageUnavailable,
            LocalIdentityUnavailable,
            ResourceAuthorityError,
            TransactionError,
            OSError,
            ValueError,
        ) as exc:
            raise SpatialSemanticCandidateStoreError(
                "Spatial source facts are unavailable."
            ) from exc

    def read(self, *, focus_session_id, focus_turn_id):
        with self._session() as (session, principal):
            if session.conversations.get_private_session(focus_session_id, principal) is None:
                return None
            result = session.spatial_candidates.read_private_snapshot(
                principal_scope=principal,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
            if result is not None:
                for record in (*result.focus_records, *result.candidate_records):
                    if (
                        session.conversations.get_private_session(record.session_id, principal)
                        is None
                    ):
                        raise ResourceAuthorityError("Spatial conversation is unavailable.")
                    _require_message_facts(session, record)
            return result

    @contextmanager
    def message_content(self, records):
        """Authorize one bounded materialization page in a coherent snapshot."""
        with self._session() as (session, principal):
            for record in records:
                if session.conversations.get_private_session(record.session_id, principal) is None:
                    raise ResourceAuthorityError("Spatial conversation is unavailable.")
                _require_message_facts(session, record)
            yield session.structured_content

    def require_disclosure(self, nodes=(), *, focus_session_id=None):
        """Recheck current ownership before releasing cached success or failure content."""
        with self._session() as (session, principal):
            conversations = {node.session_id for node in nodes}
            if focus_session_id is not None:
                conversations.add(focus_session_id)
            for conversation_id in conversations:
                conversation = session.conversations.get_private_session(conversation_id, principal)
                if conversation is None or conversation.archived:
                    raise ResourceAuthorityError("Spatial disclosure authority is unavailable.")

    def lifecycle_identity(self, *, app_home, plugin_id):
        if app_home != self.home:
            raise CoreStorageUnavailable("Spatial runtime belongs to another home.")
        with self._session() as (session, _):
            records, statuses = configuration_facts_for_session(session)
            records = tuple(record for record in records if record.plugin_id == plugin_id)
            status = statuses.get(plugin_id)
            if (
                len(records) != 1
                or records[0].state is not PluginLifecycleState.ENABLED
                or status is None
                or not status.activated
                or status.version != records[0].version
            ):
                return None
            return ActivatedPluginManifestDigest(
                plugin_id=plugin_id,
                manifest_digest=status.manifest_digest,
                runtime_artifact_revision=status.runtime_artifact_revision,
            )


def _require_message_facts(session, record):
    for kind, prefix, sequence in (
        ("accepted", "submitted", record.accepted_event_sequence),
        ("completed", "output", record.completed_event_sequence),
    ):
        event = session.events.get_event_at_sequence(sequence)
        if (
            event is None
            or event.source != "kernel.conversation.runtime"
            or event.event_type != "kernel.conversation.turn." + kind
            or event.payload.get("conversation_id") != record.session_id
            or event.payload.get("turn_id") != record.turn_id
            or event.payload.get(prefix + "_message_id") != getattr(record, prefix + "_message_id")
            or event.payload.get(prefix + "_content_object_id")
            != getattr(record, prefix + "_content_object_id")
        ):
            raise SpatialSemanticCandidateStoreError("Spatial message provenance is unavailable.")
