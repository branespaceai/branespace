"""Prompt-owned canonical OAuth registration/choice facts below factories.

Historical records and current registration configuration use the complete
authorization change proof. Direct binding and permission rows stay fresh.
Writer reuse is confined to its pristine native phase excluding every writer.
"""

from functools import lru_cache
from sys import modules
from types import FunctionType

from branespace.data_layer.authorization_journal.ceremony.projection import ceremony_graph_reads
from branespace.data_layer.transactions.canonical_commands import eligible_fixed_observation
from branespace.data_layer.transactions.observations import (
    TransactionObservations,
    detached,
    fixed_writer_reads_excluded,
    graph_reader_implementations,
    native_readers_match,
    read_graph_observation,
)
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import current_slot, input_query, selection_history


def provenance_dependencies(implementations, graph_reader):
    """Capture native and shared validator implementations once at adapter import."""
    names = {__name__, selection_history.__name__, current_slot.__name__, input_query.__name__,
             ceremony_graph_reads.__name__, graph_reader.__module__}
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
                bindings.extend((members, key, member) for key, member in members.items()
                                if type(member) in (FunctionType, staticmethod, classmethod))
    return tuple(bindings)


def provenance_readers_match(dependencies):
    """Compare captured bindings without rebuilding namespaces on every read."""
    return all(namespace.get(name) is original for namespace, name, original in dependencies)


def read_provenance(store, key, read, *, implementations, dependencies, additional_readers=(),
                    current_configuration=False):
    """Retain only under the explicitly bound prompt owner's complete change proof."""
    # A substituted helper must also bypass the older phase memo: its prior
    # answer cannot stand in for running a newly supplied validator.
    if not provenance_readers_match(dependencies):
        return read()

    def acquire():
        return read_graph_observation(store, key, read, participant=None,
            implementations=implementations, additional_readers=additional_readers)

    transactions = store._transactions
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase and eligible_fixed_observation(transactions) is None:
        return acquire()
    owners = (store, store._events, store._branes, store._relations, *additional_readers)
    if not native_readers_match(owners, implementations, store._connection):
        return read()
    session = phase.session
    if (session.transactions is not transactions or session._connection is not store._connection
            or any(getattr(owner, '_transactions', None) is not None
                   and owner._transactions is not transactions for owner in owners)):
        raise TransactionScopeError('OAuth provenance belongs to another native owner.')
    phase.require_scope(phase.scope)
    if current_configuration and phase.scope is not None:
        records = _writer_configuration_records(phase)
        return (read() if records is None else records.read(
            ('oauth_current_configuration', type(store), phase, key), read))
    observation = getattr(session, '_prompt_observations', None)
    if observation is None:
        return acquire()
    result = observation.read_in_session(session, ('oauth_provenance', type(store), key), acquire,
        dependency='authorization', skip_result=None)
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
    from branespace.data_layer.transactions.admission_rows import phase_record_observations

    fixed = getattr(phase, "_fixed_graph_records", None)
    if fixed is not None:
        return phase_record_observations(phase)
    if not fixed_writer_reads_excluded(phase.session):
        return None
    transactions = phase.session.transactions
    records = transactions.observations
    witness = getattr(records, '_witness', None)
    native = transactions._observation_witness
    if (type(records) is not TransactionObservations
            or getattr(witness, '__self__', None) is not transactions
            or getattr(witness, '__func__', None) is not getattr(native, '__func__', None)):
        return None
    # This witness refuses reuse after own DML/savepoint rollback; the exact
    # phase in each key additionally prevents crossing native visits.
    return records


def activation_dependencies(store_type):
    """Pin the bounded activation query/decoders when each native adapter loads."""
    from branespace.kernel.domain.extensions import plugins
    from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
    from branespace.kernel.services.extensions.plugins import activation, activation_current

    bindings = []
    for module in (modules[store_type.__module__], modules[__name__], activation, activation_current):
        namespace = vars(module)
        bindings.extend((namespace, key, value) for key, value in tuple(namespace.items())
                        if callable(value) or key.startswith(("ACTIVATION_", "_EVENT_FIELDS")))
    for cls in (plugins.PluginLifecycleRecord, PluginActivationCurrentFacts,
                activation.PluginActivationStatus):
        members = vars(cls)
        bindings.extend((members, key, value) for key, value in members.items()
                        if type(value) in (FunctionType, staticmethod, classmethod))
    namespace = vars(plugins)
    bindings.extend((namespace, key, namespace[key]) for key in (
        'validate_lifecycle_identifier', 'validate_lifecycle_string', 'validate_lifecycle_version',
        'validate_plugin_lifecycle_state', 'validate_durable_plugin_lifecycle_state',
        'PluginLifecycleState', 'PluginLifecycleValidationError', 'IDENTIFIER_PATTERN',
        'VERSION_PATTERN', 'DURABLE_PLUGIN_LIFECYCLE_STATES',
    ))
    return graph_reader_implementations(store_type), tuple(bindings)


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
    return tuple(binding for binding in module._EVENT_COMMAND_IMPLEMENTATIONS
                 if binding[0] is namespace
                 and binding[1] in ("_event", "event_from_row", "read_stored_event"))


def read_activation_configuration(store, session, *, plugin_ids, dependencies, dialect):
    """Retain only inert canonical facts; caller repeats its source/runtime join."""
    from branespace.data_layer.transactions.event_commands import _original_stored_event_decoder

    def read():
        return store.current_activation_facts(plugin_ids=plugin_ids)

    implementations, bindings = dependencies
    if (type(plugin_ids) is not tuple or any(type(value) is not str for value in plugin_ids)
            or not native_readers_match((store,), implementations, session._connection)
            or not provenance_readers_match(bindings)
            or not provenance_readers_match(_activation_event_readers(dialect))
            or not _original_stored_event_decoder()):
        return read()
    transactions = session.transactions
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase and eligible_fixed_observation(transactions) is None:
        return read()
    if (phase.session is not session or transactions._connection is not store._connection
            or getattr(store, '_transactions', transactions) is not transactions):
        raise TransactionScopeError('Activation facts belong to another native owner.')
    phase.require_scope(phase.scope)
    if phase.scope is not None:
        records = _writer_configuration_records(phase)
        return (read() if records is None else records.read(
            ('oauth_activation', type(store), phase, plugin_ids), read))
    observation = getattr(session, '_prompt_observations', None)
    if observation is None:
        return read()
    result = observation.read_in_session(session,
        ('oauth_activation', type(store), plugin_ids), read, dependency='authorization')
    return detached(result)
