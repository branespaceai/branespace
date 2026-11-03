"""Own each short sign-in observation; no database transaction spans an effect."""

from contextlib import contextmanager

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)


def source_selectors(attempt):
    if attempt._saved_approval is not None:
        parents = attempt._saved_approval.payload["parents"]
        connection_id = parents["connection_id"]
        registration_id = parents["registration_id"]
        selection_id = parents["registration_selection_id"]
    elif attempt._options is not None:
        inputs = attempt._options.inputs
        connection_id = inputs.origin.connection_id
        registration_id = inputs.registration.payload["registration_id"]
        selection_id = inputs.selection.payload["selection_id"]
    else:
        return None
    return dict(
        connection_id=connection_id, registration_id=registration_id, selection_id=selection_id,
        source_id=attempt._source_id if attempt._revision is not None else None,
    )


@contextmanager
def discovery_storage(attempt, *, readonly, live):
    selectors = source_selectors(attempt)
    if not live or selectors is None:
        # The first options lookup has not chosen exact source coordinates.
        # Non-live cleanup must not depend on a still-active source or plugin.
        with (
            attempt._provider.session(readonly=readonly) as storage,
            storage.read_snapshot() if readonly else storage.transaction() as scope,
        ):
            yield storage, None if readonly else scope, None, None
        return
    if attempt._source_confirmation is None:
        attempt._source_confirmation = attempt._provider.oauth_source_confirmation_reader()
        attempt._resources.callback(attempt._source_confirmation.close)
    with (
        attempt._provider.phase_session(readonly=readonly) as owner,
        _borrow_observed_runtime_sources(
            home=attempt._home, plugin_source_roots=attempt._roots,
            mounted_runtime=attempt._mounted, runtime=attempt._runtime,
        ) as borrowed,
    ):
        facts = None

        def acquire(storage, scope):
            nonlocal facts
            if attempt._source_reader is None:
                attempt._source_reader = storage.oauth_source_reader()
            observation, facts = attempt._source_reader.acquire(
                storage, **selectors, plugin_ids=borrowed.plugin_ids, runtime_cursor=borrowed.cursor,
            )
            return observation, facts

        def confirm(cursor):
            from .discovery import OAuthDiscoveryUnavailable

            borrowed.require_current()
            current = attempt._source_confirmation.observe_phase(facts.confirmation, cursor=cursor)
            if not facts.same_dependencies(current):
                raise OAuthDiscoveryUnavailable
            borrowed.require_current()
            if attempt._owner is not None:
                attempt._owner.require_current()
            return current.observation

        with owner.observation_phase(acquire, confirm, writer=not readonly) as (
            storage, scope, acquired,
        ):
            yield storage, scope, acquired, borrowed.source_inputs
