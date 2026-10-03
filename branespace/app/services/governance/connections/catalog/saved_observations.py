"""Fresh authority joins for pinned catalog metadata, without network discovery."""

from __future__ import annotations

import time
from contextlib import closing, nullcontext

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    _resolve_saved_catalog_snapshot,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogObservationChanged,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id


def saved_binding_observation(
    owner, revision, snapshot_id, *, maintenance, readiness_revision, require_readiness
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
        with owner._mounted.open_operation_scope() as scope:

            def read():
                # Anchor before materialization: a backward wall-clock jump
                # must not extend the final witness's monotonic lifetime.
                anchor_ms, anchor_ns = time.time_ns() // 1_000_000, time.monotonic_ns()
                with closing(connect_readonly_database(owner._path)) as database:
                    preliminary = SQLiteCatalogOperationStore(
                        database, transactions=SQLiteUnitOfWork(database)
                    ).historical_observation_at(revision)
                # Historical coordinates supply no currentness. Finish all
                # runtime materialization before the final fresh read.
                record = preliminary.record.payload
                options = owner._authority._options
                saved = options.read_selection(
                    source_id=record["authority_scope"]["remote_source_id"],
                    connection_id=record["connection_id"],
                )
                if saved is None:
                    raise ValueError
                if saved.payload["remote_client_options_snapshot_id"] != snapshot_id:
                    raise RemoteCatalogObservationChanged("profile_tools_changed")
                _, choices, generation, _ = options._capture(
                    snapshot_id,
                    record["authority_scope"]["remote_source_id"],
                    record["connection_id"],
                )
                selected = next(
                    item for item in choices if item.option_id == saved.payload["option_id"]
                )
                if (
                    options._require_saved_selection(selected) != saved
                    or selected.connection_revision != record["connection_revision"]
                ):
                    raise ValueError
                oauth = (
                    selected.endpoint_projection.payload["authentication_class"] == "oauth_bearer"
                )
                if oauth:
                    participants = owner._authority._prepare_catalog_participants(
                        selected, generation
                    )
                    source_fence = _borrow_published_runtime_sources(
                        home=owner._authority._home,
                        plugin_source_roots=owner._authority._roots,
                        mounted_runtime=owner._mounted,
                        runtime=generation,
                    )
                else:
                    source_fence = nullcontext(None)
                    authority, grant, recipient = owner._authority._derive_authority(
                        selected, generation, admission=False, maintenance=maintenance
                    )
                with (
                    source_fence as source_inputs,
                    closing(connect_readonly_database(owner._path)) as database,
                ):
                    transactions = SQLiteUnitOfWork(database)
                    with sqlite_read_snapshot(database):
                        if oauth:
                            journal, current_revision, readiness, resource = (
                                _resolve_saved_catalog_snapshot(
                                    database=database,
                                    transactions=transactions,
                                    home=owner._authority._home,
                                    roots=owner._authority._roots,
                                    mounted=owner._mounted,
                                    selection=selected,
                                    revision=revision,
                                    readiness_revision=readiness_revision,
                                    maintenance=maintenance,
                                    source_inputs=source_inputs,
                                )
                            )
                        else:
                            journal, current_revision, readiness, _ = SQLiteCatalogOperationStore(
                                database, transactions=transactions
                            ).saved_observation_with_readiness_and_authorization(
                                revision, readiness_revision=readiness_revision
                            )
                        current_saved = SQLiteRemoteClientSelectionStore(
                            database, transactions=transactions
                        ).get(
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
                # Successful snapshot and reader closure precede publication.
                now = time.time_ns() // 1_000_000
                cutoff = anchor_ns + (fact["expires_at_epoch_ms"] - anchor_ms) * 1_000_000
                if require_readiness and (
                    not fact["observed_at_epoch_ms"] <= now < fact["expires_at_epoch_ms"]
                    or time.monotonic_ns() >= cutoff
                ):
                    raise RemoteCatalogReadinessExpired("remote_catalog_readiness_expired")
                return _SavedBindingObservation(
                    selected,
                    generation,
                    recipient,
                    authority,
                    journal,
                    current_revision,
                    cutoff,
                    fact["expires_at_epoch_ms"],
                )

            return scope._run_while_active(read)
    except CatalogObservationChanged, RemoteCatalogObservationChanged:
        raise RemoteCatalogObservationChanged("profile_tools_changed") from None
    except RemoteCatalogReadinessExpired:
        raise
    except Exception:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_observation_unavailable") from None


def selected_binding_observations(catalog, bindings):
    """Join exact saved lineage even when its readiness has expired; never renew it."""
    from .bindings import _require_saved_binding_metadata

    observations = {}
    for binding in bindings:
        value = binding.payload
        key = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
        if key not in observations:
            with closing(connect_readonly_database(catalog._path)) as db:
                _, readiness_revision, _, _ = SQLiteCatalogOperationStore(
                    db, transactions=SQLiteUnitOfWork(db)
                ).saved_observation_with_readiness_and_authorization(key[0])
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
