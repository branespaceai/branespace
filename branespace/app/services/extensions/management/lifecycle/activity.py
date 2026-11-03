"""Pin one selected Core reader for local lifecycle and onboarding admission."""


def selected_agent_activity_reader(home, *, storage_provider):
    if storage_provider is None:
        raise TypeError("Lifecycle activity requires the caller's selected storage.")

    def has_pending_activity():
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return session.plugin_activity.has_pending_agent_activity() or bool(
                session.routing_attempts.pending()
            )

    return has_pending_activity
