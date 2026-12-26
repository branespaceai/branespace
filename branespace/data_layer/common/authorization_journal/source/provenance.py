"""Prompt-owned canonical OAuth registration/choice facts below factories.

Historical records and current registration configuration use the complete
authorization change proof. Direct binding and permission rows stay fresh.
Writer reuse is confined to its pristine native phase excluding every writer.
"""

from contextlib import contextmanager
from functools import lru_cache
from sys import modules
from types import FunctionType

from branespace.data_layer.common.authorization_journal.ceremony.projection import (
    ceremony_graph_reads,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.canonical_commands import (
    eligible_fixed_observation,
    read_prompt_authorization,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
    graph_reader_implementations,
    native_readers_match,
    read_graph_observation,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import current_slot, input_query, selection_history


def selection_readers(store):
    registrations = store._registrations
    return (
        store,
        store._events,
        store._branes,
        store._relations,
        registrations,
        registrations._events,
        registrations._branes,
        registrations._relations,
    )


def resource_binding(journal, binding_digest):
    """The resource owner also needs the registration selected by this binding's approval."""
    read = journal.get_for_binding_digest
    original = getattr(type(journal), "_original_binding_reader", None)
    if original is not None and getattr(read, "__func__", None) is original:
        return read(binding_digest, _resource_source=True)
    return read(binding_digest)


def selection_readers_current(store, owners, implementations, dependencies):
    return (
        provenance_readers_match(dependencies)
        and native_readers_match(owners, implementations, store._connection)
        and all(
            getattr(owner, "_transactions", None) is None
            or owner._transactions is store._transactions
            for owner in owners
        )
    )


def selection_for_approval(store, journal, approval, implementations, dependencies):
    """Use a current selection only when its canonical parents predate its publication.

    The source reader checks the registration, connection and source heads and their
    relation graphs together. A superseded selection belongs to the historical reader.
    """
    parents = approval.payload["parents"]
    selection_id = parents["registration_selection_id"]
    if (
        journal._db is store._connection
        and journal._transactions is store._transactions
        and selection_readers_current(
            store, selection_readers(store), implementations, dependencies
        )
    ):
        registration = parents["registration_record"]
        try:
            current = journal.get_catalog_source_inputs(
                connection_id=parents["connection_id"],
                registration_id=registration["registration_id"],
                selection_id=selection_id,
                source_id=registration["origin"].get("remote_source_brane_id"),
                expected_authorization_id=approval.payload["authorization_id"],
                authorization_profile_id=parents["authorization_profile_id"],
            )
        except ValueError, KeyError, RuntimeError:
            pass
        else:
            if current.selection.digest == parents["registration_selection_digest"]:
                return current.selection
    return store.get_selection(selection_id)


def _registration_readers(store):
    return (
        store._registrations,
        store._registrations._events,
        store._registrations._branes,
        store._registrations._relations,
    )


def validated_selection(store, selection_id, parent, implementations, dependencies):
    return read_provenance(
        store,
        ("selection", selection_id),
        lambda: store._read_selection(selection_id, **parent),
        implementations=implementations,
        dependencies=dependencies,
        additional_readers=_registration_readers(store),
    )


def checked_selection_slot(store, slot_digest, implementations, dependencies):
    if not provenance_readers_match(dependencies):
        return store._read_checked_slot(slot_digest)
    return read_graph_observation(
        store,
        ("slot", slot_digest),
        lambda: store._read_phase_slot(slot_digest),
        participant=None,
        implementations=implementations,
        additional_readers=_registration_readers(store),
    )


def current_selection_pair(
    store, registration_slot_digest, selection_slot_digest, implementations, dependencies
):
    owners = selection_readers(store)
    if (
        type(registration_slot_digest) is not str
        or type(selection_slot_digest) is not str
        or not selection_readers_current(store, owners, implementations, dependencies)
    ):
        return (
            store._registrations.get_current(registration_slot_digest),
            store.get_current(selection_slot_digest),
        )
    with store._snapshot():
        return read_provenance(
            store,
            ("current_pair", registration_slot_digest, selection_slot_digest),
            lambda: store._read_current_pair(registration_slot_digest, selection_slot_digest),
            implementations=implementations,
            dependencies=dependencies,
            additional_readers=owners[4:],
            current_configuration=True,
        )


def checked_selection_pair(
    store, registration_slot_digest, selection_slot_digest, registration, selection
):
    slot, records, _ = store._registrations._read_checked_slot(
        registration_slot_digest,
        _current=registration,
    )
    current_registration = (
        None if slot.current is None else records[slot.current.registration_id][0]
    )
    slot, records = store._read_checked_slot(
        selection_slot_digest,
        _current=selection,
        **registration_for_pair(store, current_registration),
    )
    current_selection = None if slot.current is None else records[slot.current.registration_id][0]
    return current_registration, current_selection


def registration_for_pair(store, registration):
    """The just-validated registration can supply the historical parent in this stable cut."""
    if registration is None:
        return {}
    transactions = store._transactions
    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        phase.require_scope(phase.scope)
        if phase.scope is None or fixed_writer_reads_excluded(phase.session):
            return {"paired_registration": registration}
    return {}


def provenance_dependencies(implementations, graph_reader, *shared):
    """Capture native and shared validator implementations once at adapter import."""
    names = {
        __name__,
        selection_history.__name__,
        current_slot.__name__,
        input_query.__name__,
        ceremony_graph_reads.__name__,
        graph_reader.__module__,
    }
    names.update(module.__name__ for module in shared)
    names.update(cls.__module__ for cls, _ in implementations)
    bindings = []
    for name in sorted(names):
        module = modules[name]
        namespace = vars(module)
        for key, value in tuple(namespace.items()):
            if not callable(value):
                continue
            bindings.append((namespace, key, value))
            if isinstance(value, type) and value.__module__ == module.__name__:
                members = vars(value)
                bindings.extend(
                    (members, key, member)
                    for key, member in members.items()
                    if type(member) in (FunctionType, staticmethod, classmethod)
                )
    return ImplementationBindings(bindings)


def provenance_readers_match(dependencies):
    """Compare captured bindings without rebuilding namespaces on every read."""
    if type(dependencies) is ImplementationBindings:
        return dependencies.current()
    return all(namespace.get(name) is original for namespace, name, original in dependencies)


def read_provenance(
    store,
    key,
    read,
    *,
    implementations,
    dependencies,
    additional_readers=(),
    current_configuration=False,
):
    """Retain only under the explicitly bound prompt owner's complete change proof."""
    # A substituted helper must also bypass the older phase memo: its prior
    # answer cannot stand in for running a newly supplied validator.
    if not provenance_readers_match(dependencies):
        return read()

    def acquire():
        return read_graph_observation(
            store,
            key,
            read,
            participant=None,
            implementations=implementations,
            additional_readers=additional_readers,
        )

    transactions = store._transactions
    phase = transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        and eligible_fixed_observation(transactions) is None
    ):
        return acquire()
    owners = (store, store._events, store._branes, store._relations, *additional_readers)
    if not native_readers_match(owners, implementations, store._connection):
        return read()
    session = phase.session
    if (
        session.transactions is not transactions
        or session._connection is not store._connection
        or any(
            getattr(owner, "_transactions", None) is not None
            and owner._transactions is not transactions
            for owner in owners
        )
    ):
        raise TransactionScopeError("OAuth provenance belongs to another native owner.")
    phase.require_scope(phase.scope)
    if current_configuration and phase.scope is not None:
        records = _writer_configuration_records(phase)
        return (
            read()
            if records is None
            else records.read(("oauth_current_configuration", type(store), phase, key), read)
        )
    observation = getattr(session, "_prompt_observations", None)
    if observation is None:
        return acquire()
    result = read_prompt_authorization(
        session, observation, ("oauth_provenance", type(store), key), acquire, skip_result=None
    )
    # Neither caller mutations nor a later factory instance may change the
    # private record retained by the prompt owner.
    return detached(result)


def _writer_configuration_records(phase):
    """Use the existing live writer witness, never a prompt or borrowed memo."""
    if type(phase) is not StorageObservationPhase:
        # The closed invocation writer lends only its unchanged authorization
        # domain. Its proof retires around writes, callbacks and rollback.
        if eligible_fixed_observation(phase.session.transactions) is not phase:
            return None
        return phase._prompt_observation_loan.records
    if phase.scope is None or phase._repository_write_depth:
        return None
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations

    return phase_record_observations(phase)


def activation_dependencies(store_type):
    """Pin the bounded activation query/decoders when each native adapter loads."""
    from branespace.data_layer.common.runtime import plugin_lifecycle
    from branespace.kernel.domain.extensions import plugins
    from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
    from branespace.kernel.services.extensions.plugins import activation, activation_current

    bindings = []
    for module in (
        modules[store_type.__module__],
        modules[__name__],
        activation,
        activation_current,
        plugin_lifecycle,
    ):
        namespace = vars(module)
        bindings.extend(
            (namespace, key, value)
            for key, value in tuple(namespace.items())
            if callable(value) or key.startswith(("ACTIVATION_", "_EVENT_FIELDS"))
        )
    for cls in (
        plugins.PluginLifecycleRecord,
        PluginActivationCurrentFacts,
        activation.PluginActivationStatus,
    ):
        members = vars(cls)
        bindings.extend(
            (members, key, value)
            for key, value in members.items()
            if type(value) in (FunctionType, staticmethod, classmethod)
        )
    namespace = vars(plugins)
    bindings.extend(
        (namespace, key, namespace[key])
        for key in (
            "validate_lifecycle_identifier",
            "validate_lifecycle_string",
            "validate_lifecycle_version",
            "validate_plugin_lifecycle_state",
            "validate_durable_plugin_lifecycle_state",
            "PluginLifecycleState",
            "PluginLifecycleValidationError",
            "IDENTIFIER_PATTERN",
            "VERSION_PATTERN",
            "DURABLE_PLUGIN_LIFECYCLE_STATES",
        )
    )
    return graph_reader_implementations(store_type), ImplementationBindings(bindings)


@lru_cache(maxsize=5)
def _activation_event_readers(dialect):
    """Borrow import-time originals, including the decoder's local import."""
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.events import store as module
    elif dialect == "oracle":
        from branespace.data_layer.oracle.substrate import events as module
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.substrate import events as module
    elif dialect == "mysql":
        from branespace.data_layer.mysql.substrate import events as module
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.substrate import events as module
    else:
        raise ValueError("Unrecognized native storage engine.")
    namespace = vars(module)
    return tuple(
        binding
        for binding in module._EVENT_COMMAND_IMPLEMENTATIONS
        if binding[0] is namespace
        and binding[1] in ("_event", "event_from_row", "read_stored_event")
    )


@contextmanager
def catalog_activation_selectors(catalog, plugin_ids):
    """Offer exact manifest selectors while the catalog reads its OAuth registration."""
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded

    phase = getattr(catalog._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.catalog_operations is not catalog
        or phase.session._connection is not catalog._connection
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
        or type(plugin_ids) is not tuple
        or not 0 < len(plugin_ids) <= 512
        or any(type(key) is not str for key in plugin_ids)
    ):
        yield
        return
    previous = getattr(phase, "_catalog_activation_selectors", None)
    phase._catalog_activation_selectors = plugin_ids
    try:
        yield True
    finally:
        phase._catalog_activation_selectors = previous


def read_activation_configuration(store, session, *, plugin_ids, dependencies, dialect):
    """Retain only inert canonical facts; caller repeats its source/runtime join."""
    from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
        _original_stored_event_decoder,
    )

    def read():
        return store.current_activation_facts(plugin_ids=plugin_ids)

    implementations, bindings = dependencies
    if (
        type(plugin_ids) is not tuple
        or any(type(value) is not str for value in plugin_ids)
        or not native_readers_match((store,), implementations, session._connection)
        or not provenance_readers_match(bindings)
        or not provenance_readers_match(_activation_event_readers(dialect))
        or not _original_stored_event_decoder()
    ):
        return read()
    transactions = session.transactions
    phase = transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        and eligible_fixed_observation(transactions) is None
    ):
        return read()
    if (
        phase.session is not session
        or transactions._connection is not store._connection
        or getattr(store, "_transactions", transactions) is not transactions
    ):
        raise TransactionScopeError("Activation facts belong to another native owner.")
    phase.require_scope(phase.scope)
    borrowed = getattr(phase, "_catalog_activation_rows", None)
    if borrowed is not None:
        from branespace.data_layer.common.authorization_journal.phase import activation
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )

        phase._catalog_activation_rows = None
        selected_store, selected_ids, checkpoint, rows = borrowed
        if (
            selected_store is store
            and plugin_ids == selected_ids
            and type(phase) is StorageObservationPhase
            and (phase.scope is None or fixed_writer_reads_excluded(session))
            and activation.catalog_program_current()
            and checkpoint == phase.read_checkpoint(phase.scope)
        ):
            # The source catalog can declare plugins this node has never installed.
            # Its native lifecycle reader returns just the present canonical rows.
            return activation.decode_records(
                rows, plugin_ids=plugin_ids, dialect=dialect, require_all=False
            )
    if phase.scope is not None:
        records = _writer_configuration_records(phase)
        return (
            read()
            if records is None
            else records.read(("oauth_activation", type(store), phase, plugin_ids), read)
        )
    observation = getattr(session, "_prompt_observations", None)
    if observation is None:
        return read()
    result = observation.read_in_session(
        session,
        ("oauth_activation", type(store), plugin_ids),
        read,
        dependency="authorization",
        allow_snapshot_result=True,
    )
    return detached(result)
