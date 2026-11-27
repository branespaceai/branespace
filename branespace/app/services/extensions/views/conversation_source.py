"""Selected storage and active renderer facts shared by conversation-bound views."""

from pathlib import Path

from branespace.app.services.extensions.runtime import current_runtime_loading_result
from branespace.app.services.extensions.runtime.loading.storage import runtime_facts_in_snapshot
from branespace.app.services.extensions.views.catalog import project_activated_plugin_view_types
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class ConversationViewSource:
    def __init__(self, *, home, source_roots, mounted_runtime, storage_provider):
        self.home, self.roots, self.runtime = Path(home), tuple(source_roots), mounted_runtime
        self.storage_provider = storage_provider
        if storage_provider is None:
            raise TypeError("Conversation views require a storage provider")
        self._history, self._principal = None, None
        if mounted_runtime is not None:
            publication = current_runtime_loading_result(mounted_runtime)._publication_metadata
            if publication is None or publication.home != resolve_home(self.home):
                raise CoreStorageUnavailable("Conversation view runtime storage is unavailable.")
            self._history = publication.history

    def _require_current(self, session, scope=None):
        if scope is not None:
            session.require_participants(scope)
        history = session.history.require_current(self._history, scope=scope)
        identity = session.local_identity.read()
        if identity is None:
            raise CoreStorageUnavailable("Conversation view personal authority is unavailable.")
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        session.ownership.require_private_scope(principal)
        if self._principal is not None and principal != self._principal:
            raise CoreStorageUnavailable("Conversation view personal authority changed.")
        self._history, self._principal = history, principal
        return principal

    def _require_conversation(self, session, conversation_id):
        conversation = session.conversations.get_private_session(conversation_id, self._principal)
        if conversation is None:
            raise CoreStorageUnavailable("Private conversation is unavailable.")
        return conversation

    def _views(self, session, bridge_version=4):
        _, records, statuses, _ = runtime_facts_in_snapshot(session, expected_history=self._history)
        return project_activated_plugin_view_types(
            app_home=self.home,
            plugin_source_roots=self.roots,
            lifecycle_records=records,
            activation_statuses=statuses,
            bridge_version=bridge_version,
        )
