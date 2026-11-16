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
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogObservationChanged,
    CatalogOperationStore,
    PublicSavedBindingFacts,
)

from . import authority as _preparation_authority
from . import client_options as _preparation_options
from . import participants as _preparation_participants
from .runtime_observation import _catalog_read_session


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
    source_id=None,
    prompt_observations=None,
):
    """Validate a saved Profile's lineage without recovering discovery contents."""
    from .discovery import (
        RemoteCatalogDiscoveryUnavailable,
        RemoteCatalogObservationChanged,
        RemoteCatalogReadinessExpired,
        _SavedBindingObservation,
    )

    try:
        if not require_readiness and readiness_revision is not None and (
            type(readiness_revision) is not int or readiness_revision <= 0
        ):
            raise ValueError
        if owner._closed.is_set() or owner._authority._closed:
            raise ValueError
        generation = owner._mounted.loading_result_for_host(
            app_home=owner._authority._home, source_roots=owner._authority._roots
        )
        mounted_generation, source_locator = generation, source_id
        original_writer = (
            source_inputs is not None and transaction_scope is not None
            and _original_source_pipeline(owner)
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
                public = _public_saved_observation(
                    owner, revision, snapshot_id, source_id=source_locator,
                    readiness_revision=readiness_revision, maintenance=maintenance,
                    generation=mounted_generation, storage=storage_session,
                    source_inputs=published_inputs, namespace=namespace_observation,
                    transaction_scope=transaction_scope, anchor_ms=anchor_ms, anchor_ns=anchor_ns,
                    prompt_observations=prompt_observations,
                )
                if public is not NotImplemented:
                    return public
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
                from .prompt_observation import saved_preparation

                prepared = saved_preparation(owner, saved=saved, record=record, snapshot_id=snapshot_id,
                    generation=mounted_generation, storage=storage_session, inputs=published_inputs,
                    namespace=namespace_observation, observations=prompt_observations)
                if prepared is not None:
                    selected, generation, participants = prepared
                    authentication = selected.endpoint_projection.payload["authentication_class"]
                    oauth = authentication == "oauth_bearer"
                    if not oauth:
                        recipient = (_preparation_authority.prepare_static_recipient(
                            home=owner._authority._home, selection=selected, effective=participants[3],
                            storage_session=storage_session,
                        ) if authentication == "static_bearer" else None)
                        authority, grant, recipient = owner._authority._catalog_scope_from_participants(
                            selected, generation, participants, oauth=None, recipient=recipient,
                        )
                else:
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
                    # Supplied inert sources do not carry namespace authority. The
                    # original materializers may read it afresh in this same writer.
                    writer_scope = (
                        transaction_scope
                        if original_writer and namespace_observation is None
                        and _original_source_pipeline(owner)
                        else None
                    )
                    if oauth:
                        participants = owner._authority._prepare_catalog_participants(
                            selected, generation, _source_inputs=published_inputs,
                            **({} if namespace_observation is None else {
                                "_namespace_observation": namespace_observation,
                            }),
                            **({} if writer_scope is None else {
                                "_storage_session": storage_session, "_transaction_scope": writer_scope,
                            }),
                        )
                    else:
                        authority, grant, recipient = owner._authority._derive_authority(
                            selected,
                            generation,
                            admission=False,
                            maintenance=maintenance,
                            # A custom materializer has no borrowed-writer authority.
                            # Keep its original independent fresh namespace read;
                            # canonical saved facts are still checked in this writer.
                            _storage_session=(storage_session if transaction_scope is None
                                or writer_scope is not None or namespace_observation is not None
                                else None),
                            _source_inputs=published_inputs,
                            **({} if namespace_observation is None else {
                                "_namespace_observation": namespace_observation,
                            }),
                            **({} if writer_scope is None else {"_transaction_scope": writer_scope}),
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
                    fact["observed_at_epoch_ms"],
                ), fact["observed_at_epoch_ms"]

            observation, observed_at = scope._run_while_active(lambda: read(storage_session))
        # Check the original deadline after all owned readers and leases close.
        # Cleanup latency must never turn an expired witness into currentness.
        if require_readiness:
            require_saved_readiness(observation)
        return observation
    except CatalogObservationChanged, RemoteCatalogObservationChanged:
        raise RemoteCatalogObservationChanged("profile_tools_changed") from None
    except RemoteCatalogReadinessExpired:
        raise
    except Exception:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_observation_unavailable") from None


def require_saved_readiness(observation):
    """Recheck this exact witness after its caller-owned read has closed."""
    from .discovery import RemoteCatalogReadinessExpired, _SavedBindingObservation

    if type(observation) is not _SavedBindingObservation:
        raise ValueError("remote_catalog_observation_unavailable")
    if (not observation.observed_at_epoch_ms <= time.time_ns() // 1_000_000
            < observation.expires_at_epoch_ms
            or time.monotonic_ns() >= observation.cutoff_ns):
        raise RemoteCatalogReadinessExpired("remote_catalog_readiness_expired")



def _original_source_pipeline(owner):
    """Custom materializers retain their independent callback observations."""
    from .authority import _TRANSFER_DISPATCH as authority_methods
    from .authority import RemoteCatalogAuthority
    from .client_options import _TRANSFER_DISPATCH as options_methods
    from .client_options import RemoteToolClientOptionsCatalog
    from .discovery import _TRANSFER_DISPATCH as discovery_methods
    from .discovery import RemoteCatalogDiscovery

    if (type(owner) is not RemoteCatalogDiscovery
            or RemoteCatalogDiscovery.__getattribute__ is not object.__getattribute__
            or any("__getattr__" in base.__dict__ for base in RemoteCatalogDiscovery.__mro__)):
        return False
    authority = object.__getattribute__(owner, "_authority")
    if (type(authority) is not RemoteCatalogAuthority
            or RemoteCatalogAuthority.__getattribute__ is not object.__getattribute__
            or any("__getattr__" in base.__dict__ for base in RemoteCatalogAuthority.__mro__)):
        return False
    options = object.__getattribute__(authority, "_options")
    eligible = True
    for target, expected, methods in (
        (owner, RemoteCatalogDiscovery, discovery_methods),
        (authority, RemoteCatalogAuthority, authority_methods),
        (options, RemoteToolClientOptionsCatalog, options_methods),
    ):
        if (type(target) is not expected
                or expected.__getattribute__ is not object.__getattribute__
                or any("__getattr__" in base.__dict__ for base in expected.__mro__)
                or any(expected.__dict__.get(name) is not descriptor for name, descriptor in methods)):
            return False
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


def saved_source_locator(owner, value):
    """Forward an existing locator only through the original private signatures."""
    return {"_source_id": value["source_id"]} if _original_source_pipeline(owner) else {}


def _capture_public_saved(owner, generation, source_id, readiness_revision):
    """Capture only original warm public metadata before acquiring storage."""
    if (source_id is None
            or type(readiness_revision) is not int or not _original_source_pipeline(owner)
            or not public_materializers_original()):
        return NotImplemented
    try:
        require_correlation_id(source_id)
    except ValueError:
        pass
    else:
        return NotImplemented  # Custom sources keep their ordinary live owner.
    options = owner._authority._options
    if (options._mounted is not owner._mounted
            or options._clock is not type(options).__init__.__kwdefaults__["monotonic"]):
        return NotImplemented
    sources = tuple(facet for contribution in generation.function_tool_contributions
                    for facet in contribution.remote_sources if facet.payload["source_id"] == source_id)
    if len(sources) != 1 or sources[0].payload["authentication_class"] != "none":
        return NotImplemented
    connection_type = sources[0].payload["connection_type_id"]
    with options._lock:
        options._expire()
        retained = options._published_declarations
        if (retained is None or retained[0] is not generation
                or retained[1] is not generation._publication_metadata
                or connection_type not in retained[2]):
            return NotImplemented
        declaration = retained[2][connection_type]
    return retained, declaration, connection_type


def _public_saved_observation(
    owner, revision, snapshot_id, *, source_id, readiness_revision, maintenance,
    generation, storage, source_inputs, namespace, transaction_scope, anchor_ms, anchor_ns,
    prompt_observations=None,
):
    """Materialize one complete public fact set; no provider callback or renewal."""
    if storage is None or source_inputs is None or namespace is None:
        return NotImplemented
    captured = _capture_public_saved(owner, generation, source_id, readiness_revision)
    if captured is NotImplemented:
        return NotImplemented
    read = getattr(storage.catalog_operations, "public_saved_binding_facts", None)
    checkpoint_reader = getattr(storage.transactions, "phase_checkpoint", None)
    require_unchanged = getattr(storage.transactions, "require_phase_unchanged", None)
    if (read is None
            or getattr(read, "__func__", None) is CatalogOperationStore.public_saved_binding_facts
            or not callable(checkpoint_reader) or not callable(require_unchanged)):
        return NotImplemented
    checkpoint = checkpoint_reader(transaction_scope)
    facts = read(revision, source_id=source_id, readiness_revision=readiness_revision, scope=transaction_scope)
    if facts is NotImplemented:
        return NotImplemented
    if type(facts) is not PublicSavedBindingFacts:
        raise ValueError
    history = generation._publication_metadata.history
    storage.history.require_current(history)
    materialized = False
    def materialize():
        nonlocal materialized
        materialized = True
        return _materialize_public_saved(
            owner, snapshot_id, generation=generation, facts=facts, captured=captured,
            source_inputs=source_inputs, namespace=namespace, maintenance=maintenance,
            anchor_ms=anchor_ms, anchor_ns=anchor_ns,
        )
    result = (materialize() if prompt_observations is None else prompt_observations.read_in_session(
        storage, ("catalog.saved", id(owner), revision, snapshot_id, source_id, readiness_revision,
                  maintenance, id(generation), id(captured[0]), id(captured[1])), materialize,
    ))
    if not materialized:
        # Even a proven private derivation consumes this exit's fresh public
        # namespace witness. The witness itself is never borrowed or retained.
        current = namespace.consume(
            home=owner._authority._home, roots=owner._authority._roots, mounted=owner._mounted,
            selected=(result[0].authority.payload["provider"]["provider_plugin_id"],), strict=True,
        )
        if current is not generation:
            raise ValueError
    storage.history.require_current(history)
    require_unchanged(transaction_scope, checkpoint)
    return result


def _materialize_public_saved(
    owner, snapshot_id, *, generation, facts, captured, source_inputs, namespace,
    maintenance, anchor_ms, anchor_ns,
):
    """Original public validators over detached facts; no storage or provider call."""
    from .client_options import _require_remote_catalog_packages
    from .discovery import RemoteCatalogObservationChanged, _SavedBindingObservation

    retained, declaration, connection_type = captured
    options = owner._authority._options
    saved, record = facts.selection, facts.original.record.payload
    source_id = record["authority_scope"]["remote_source_id"]
    if saved is None:
        raise ValueError
    if saved.payload["remote_client_options_snapshot_id"] != snapshot_id:
        raise RemoteCatalogObservationChanged("profile_tools_changed")
    discovery, _ = source_inputs
    if discovery.errors or discovery.conflicts:
        raise ValueError
    manifests = {record.manifest.id: record.manifest for record in discovery.records}
    _require_remote_catalog_packages(manifests)
    _, choices, observed, _ = options._materialize_inputs(
        snapshot_id, source_id, record["connection_id"], facts.connection, facts.connection_revision, declaration,
        generation=generation, runtime_observation=None, fresh=None, published_inputs=source_inputs,
        discovery=discovery, manifests=manifests, custom_source=None,
    )
    selected = next(item for item in choices if item.option_id == saved.payload["option_id"])
    if (options._require_selection_record(selected, saved) != saved
            or selected.connection_revision != record["connection_revision"]
            or observed is not generation):
        raise ValueError
    authority, grant, recipient = owner._authority._derive_authority(
        selected, generation, admission=False, maintenance=maintenance,
        _source_inputs=source_inputs, _namespace_observation=namespace,
    )
    if (recipient is not None or authority.payload != record["authority_scope"]
            or grant != facts.original.record.grant):
        raise ValueError
    with options._lock:
        options._expire()
        if (options._published_declarations is not retained
                or retained[2].get(connection_type) is not declaration
                or not _original_source_pipeline(owner)):
            raise ValueError
    fact = facts.readiness.terminal_fact
    cutoff = anchor_ns + (fact["expires_at_epoch_ms"] - anchor_ms) * 1_000_000
    return _SavedBindingObservation(
        selected, generation, recipient, authority, facts.original, facts.readiness_revision,
        cutoff, fact["expires_at_epoch_ms"], fact["observed_at_epoch_ms"],
    ), fact["observed_at_epoch_ms"]



@contextmanager
def _saved_source_reader(owner, generation, source_inputs, storage_session, transaction_scope):
    """Own one fresh metadata cut, including its runtime publication frontier."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _InvocationPublicSources,
    )
    from branespace.app.services.agents.tools.authority.pending_facts import _PendingPublicSources

    if type(source_inputs) in (_PendingPublicSources, _InvocationPublicSources):
        if not _original_source_pipeline(owner):
            raise ValueError("tool_operation_review_readers_changed")
        with source_inputs.observe(owner, generation, storage_session, transaction_scope) as (inputs, namespace):
            yield storage_session, inputs, namespace
        return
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
            _catalog_read_session(owner)
            if storage_session is None
            else nullcontext(storage_session)
        ) as storage,
    ):
        yield storage


def selected_binding_observations(catalog, bindings, *, storage_session=None):
    """Join exact saved lineage even when its readiness has expired; never renew it."""
    from .bindings import _require_saved_binding_metadata

    observations = {}
    for binding in bindings:
        value = binding.payload
        key = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
        if key not in observations:
            # Select current readiness inside the observation's owned snapshot.
            # An earlier complete authority read only supplies a revision that
            # the observation would have to validate again in a separate read.
            observations[key] = saved_binding_observation(
                catalog,
                key[0],
                key[1],
                maintenance=True,
                readiness_revision=None,
                require_readiness=False,
                source_id=value["source_id"],
                storage_session=storage_session,
            )
        _require_saved_binding_metadata(binding, observations[key])
    return tuple(observations.values())


# Original scalar materializers are still used. These code pins only decide
# whether their caller may supply its read; no source facts survive that read.
_PREPARATION_MATERIALIZERS = tuple(
    (vars(module), name, value)
    for module in (_preparation_authority, _preparation_options, _preparation_participants)
    for name, value in vars(module).items() if type(value) is FunctionType
) + tuple((globals(), name, globals()[name]) for name in (
    "saved_binding_observation", "selected_binding_observations", "_original_source_pipeline",
    "_saved_source_reader", "_selected_reader",
))


def preparation_materializers_original():
    return all(namespace.get(name) is value for namespace, name, value in _PREPARATION_MATERIALIZERS)


# Independent pins for the fixed public metadata materializer.
_PUBLIC_MATERIALIZERS = tuple(
    (vars(module), name, value)
    for module in (_preparation_authority, _preparation_options, _preparation_participants)
    for name, value in vars(module).items() if type(value) is FunctionType
) + tuple((globals(), name, globals()[name]) for name in (
    "_capture_public_saved", "_materialize_public_saved", "_original_source_pipeline",
))


def public_materializers_original():
    return all(namespace.get(name) is value for namespace, name, value in _PUBLIC_MATERIALIZERS)
