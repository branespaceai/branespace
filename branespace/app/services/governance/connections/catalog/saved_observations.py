"""Fresh authority joins for pinned catalog metadata, without network discovery."""

from __future__ import annotations

import time
from contextlib import ExitStack, contextmanager, nullcontext
from types import FunctionType

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
    _borrow_published_runtime_sources,
    _mounted_publication_state,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    _resolve_saved_catalog_snapshot,
)
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id
from branespace.kernel.ports.tools.catalog_operations import CatalogObservationChanged


def saved_binding_observation(
    owner,
    revision,
    snapshot_id,
    *,
    maintenance,
    readiness_revision,
    require_readiness,
    storage_session=None,
    transaction_scope=None,
    source_inputs=None,
):
    """Validate a saved Profile's lineage without recovering discovery contents."""
    from .discovery import (
        RemoteCatalogDiscoveryUnavailable,
        RemoteCatalogObservationChanged,
        RemoteCatalogReadinessExpired,
        _SavedBindingObservation,
    )

    try:
        if not require_readiness and (
            type(readiness_revision) is not int or readiness_revision <= 0
        ):
            raise ValueError
        if owner._closed.is_set() or owner._authority._closed:
            raise ValueError
        generation = owner._mounted.loading_result_for_host(
            app_home=owner._authority._home, source_roots=owner._authority._roots
        )
        with (
            owner._mounted.open_operation_scope() as scope,
            _saved_source_reader(owner, generation, source_inputs, storage_session, transaction_scope)
            as (storage_session, published_inputs, namespace_observation),
        ):

            def read(storage_session):
                # Anchor before materialization: a backward wall-clock jump
                # must not extend the final witness's monotonic lifetime.
                anchor_ms, anchor_ns = time.time_ns() // 1_000_000, time.monotonic_ns()
                options = owner._authority._options
                with _selected_reader(owner, storage_session) as storage:
                    preliminary = storage.catalog_operations.historical_observation_at(revision)
                    record = preliminary.record.payload
                    saved = options.read_selection(
                        source_id=record["authority_scope"]["remote_source_id"],
                        connection_id=record["connection_id"],
                        _storage_session=storage,
                    )
                # Historical coordinates supply no currentness. Finish all
                # runtime materialization before the final fresh read.
                if saved is None:
                    raise ValueError
                if saved.payload["remote_client_options_snapshot_id"] != snapshot_id:
                    raise RemoteCatalogObservationChanged("profile_tools_changed")
                _, choices, generation, _ = options._capture(
                    snapshot_id,
                    record["authority_scope"]["remote_source_id"],
                    record["connection_id"],
                    _storage_session=storage_session,
                    _source_inputs=published_inputs,
                )
                selected = next(
                    item for item in choices if item.option_id == saved.payload["option_id"]
                )
                if (
                    options._require_selection_record(selected, saved) != saved
                    or selected.connection_revision != record["connection_revision"]
                ):
                    raise ValueError
                oauth = (
                    selected.endpoint_projection.payload["authentication_class"] == "oauth_bearer"
                )
                if oauth:
                    participants = owner._authority._prepare_catalog_participants(
                        selected, generation, _source_inputs=published_inputs,
                        **({} if namespace_observation is None else {
                            "_namespace_observation": namespace_observation,
                        }),
                    )
                else:
                    authority, grant, recipient = owner._authority._derive_authority(
                        selected,
                        generation,
                        admission=False,
                        maintenance=maintenance,
                        _storage_session=storage_session,
                        _source_inputs=published_inputs,
                        **({} if namespace_observation is None else {
                            "_namespace_observation": namespace_observation,
                        }),
                    )
                with _selected_reader(owner, storage_session) as storage:
                    connection, connection_revision = (
                        storage.connections.get_active_with_event_revision(selected.connection_id)
                    )
                    if (
                        connection_revision != selected.connection_revision
                        or connection_binding_digest(connection)
                        != selected.connection_binding_digest
                    ):
                        raise ValueError
                    source_id = selected.source_binding.payload["source_id"]
                    try:
                        require_correlation_id(source_id)
                    except ValueError:
                        pass  # Declared sources belong to the checked runtime generation.
                    else:
                        source = storage.remote_sources.get(source_id)
                        if (
                            source is None
                            or source.state != "active"
                            or source.connection_id != selected.connection_id
                            or source.binding != selected.source_binding
                        ):
                            raise ValueError
                    if oauth:
                        journal, current_revision, readiness, resource = (
                            _resolve_saved_catalog_snapshot(
                                storage=storage,
                                home=owner._authority._home,
                                roots=owner._authority._roots,
                                mounted=owner._mounted,
                                selection=selected,
                                revision=revision,
                                readiness_revision=readiness_revision,
                                maintenance=maintenance,
                                source_inputs=published_inputs,
                            )
                        )
                    else:
                        journal, current_revision, readiness, _ = (
                            storage.catalog_operations.saved_observation_with_readiness_and_authorization(
                                revision, readiness_revision=readiness_revision
                            )
                        )
                    current_saved = storage.remote_client_selections.get(
                        remote_client_selection_id(
                            source_id=record["authority_scope"]["remote_source_id"],
                            connection_id=record["connection_id"],
                        )
                    )
                    if journal != preliminary or current_saved != saved:
                        raise ValueError
                    if oauth:
                        authority, grant, recipient = (
                            owner._authority._catalog_scope_from_participants(
                                selected,
                                generation,
                                participants,
                                oauth=resource,
                                recipient=None,
                            )
                        )
                    fact = readiness.terminal_fact
                    if (
                        authority.payload != record["authority_scope"]
                        or grant != journal.record.grant
                    ):
                        raise ValueError
                cutoff = anchor_ns + (fact["expires_at_epoch_ms"] - anchor_ms) * 1_000_000
                return _SavedBindingObservation(
                    selected,
                    generation,
                    recipient,
                    authority,
                    journal,
                    current_revision,
                    cutoff,
                    fact["expires_at_epoch_ms"],
                ), fact["observed_at_epoch_ms"]

            observation, observed_at = scope._run_while_active(lambda: read(storage_session))
        # Check the original deadline after all owned readers and leases close.
        # Cleanup latency must never turn an expired witness into currentness.
        now = time.time_ns() // 1_000_000
        if require_readiness and (
            not observed_at <= now < observation.expires_at_epoch_ms
            or time.monotonic_ns() >= observation.cutoff_ns
        ):
            raise RemoteCatalogReadinessExpired("remote_catalog_readiness_expired")
        return observation
    except CatalogObservationChanged, RemoteCatalogObservationChanged:
        raise RemoteCatalogObservationChanged("profile_tools_changed") from None
    except RemoteCatalogReadinessExpired:
        raise
    except Exception:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_observation_unavailable") from None


def _original_source_pipeline(owner):
    """Custom materializers retain their independent callback observations."""
    from .authority import _TRANSFER_DISPATCH as authority_methods
    from .authority import RemoteCatalogAuthority
    from .client_options import _TRANSFER_DISPATCH as options_methods
    from .client_options import RemoteToolClientOptionsCatalog
    from .discovery import _TRANSFER_DISPATCH as discovery_methods
    from .discovery import RemoteCatalogDiscovery

    eligible = True
    for target, expected, methods in (
        (owner, RemoteCatalogDiscovery, discovery_methods),
        (owner._authority, RemoteCatalogAuthority, authority_methods),
        (owner._authority._options, RemoteToolClientOptionsCatalog, options_methods),
    ):
        if type(target) is not expected:
            eligible = False
            break
        for name, descriptor in methods:
            if isinstance(descriptor, property):
                eligible &= expected.__dict__.get(name) is descriptor
            else:
                original = descriptor if type(descriptor) is FunctionType else descriptor.__func__
                actual = getattr(target, name)
                eligible &= getattr(actual, "__func__", actual) is original
                if type(descriptor) is FunctionType:
                    eligible &= getattr(actual, "__self__", None) is target
                elif type(descriptor) is classmethod:
                    eligible &= getattr(actual, "__self__", None) is expected
    return eligible


@contextmanager
def _saved_source_reader(owner, generation, source_inputs, storage_session, transaction_scope):
    """Own one fresh metadata cut, including its runtime publication frontier."""
    original = _original_source_pipeline(owner)
    closed = (original and source_inputs is None
              and generation._publication_metadata is not None)
    if closed:
        state = _mounted_publication_state(owner._authority._home, owner._mounted, generation)
        with state.lock:
            state._require_namespace_inputs()
            # An incomplete published namespace still needs the ordinary
            # materializers. This local eligibility check grants no authority.
            closed = state.namespace_ready
    with ExitStack() as lifetime:
        borrow = _borrow_observed_runtime_sources if closed else _borrow_published_runtime_sources
        inputs = lifetime.enter_context(
            nullcontext(source_inputs) if source_inputs is not None else borrow(
                home=owner._authority._home, plugin_source_roots=owner._authority._roots,
                mounted_runtime=owner._mounted, runtime=generation,
            )
        )
        published_inputs = inputs.source_inputs if closed else inputs
        if original and storage_session is None and published_inputs is not None:
            custody = lifetime.enter_context(owner._provider.phase_session(
                readonly=True, expected_history=generation._publication_metadata.history,
            ))
            storage_session, _ = lifetime.enter_context(custody.admitted_read())
        namespace = None
        if closed:
            changes = storage_session.preparation_changes.read(
                cursor=inputs.cursor, runtime_only=True, scope=transaction_scope,
            )
            namespace = lifetime.enter_context(inputs.namespace_observation(changes))
        yield storage_session, published_inputs, namespace


@contextmanager
def _selected_reader(owner, storage_session):
    """Join the admitted Run's exact writer, or own a short metadata snapshot."""
    with (
        (
            owner._provider.session(readonly=True)
            if storage_session is None
            else nullcontext(storage_session)
        ) as storage,
        storage.read_snapshot() if storage_session is None else nullcontext(),
    ):
        yield storage


def selected_binding_observations(catalog, bindings):
    """Join exact saved lineage even when its readiness has expired; never renew it."""
    from .bindings import _require_saved_binding_metadata

    observations = {}
    for binding in bindings:
        value = binding.payload
        key = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
        if key not in observations:
            with catalog._provider.session(readonly=True) as storage, storage.read_snapshot():
                _, readiness_revision, _, _ = (
                    storage.catalog_operations.saved_observation_with_readiness_and_authorization(
                        key[0]
                    )
                )
            observations[key] = saved_binding_observation(
                catalog,
                key[0],
                key[1],
                maintenance=True,
                readiness_revision=readiness_revision,
                require_readiness=False,
            )
        _require_saved_binding_metadata(binding, observations[key])
    return tuple(observations.values())
