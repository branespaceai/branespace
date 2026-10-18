"""Pin one selected Core reader for local lifecycle and onboarding admission."""

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home


def selected_agent_activity_reader(home, *, storage_provider=None):
    provider = storage_provider
    if provider is None:
        provider = select_core_storage(resolve_home(home)).conversation_storage()

    def has_pending_activity():
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.plugin_activity.has_pending_agent_activity() or bool(
                session.routing_attempts.pending()
            )

    return has_pending_activity
