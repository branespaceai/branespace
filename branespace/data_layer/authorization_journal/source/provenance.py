"""Prompt-owned immutable OAuth registration/choice provenance below factories.

Only an exact historical record and its canonical publication are retained.
Current slot heads, pointers, bindings and permission decisions are not cached
here. Their owners compare fresh facts to this independently verified provenance.
"""

from sys import modules
from types import FunctionType

from branespace.data_layer.authorization_journal.ceremony.projection import ceremony_graph_reads
from branespace.data_layer.transactions.canonical_commands import eligible_fixed_observation
from branespace.data_layer.transactions.observations import (
    detached,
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


def read_provenance(store, key, read, *, implementations, dependencies, additional_readers=()):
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
    observation = getattr(session, '_prompt_observations', None)
    if observation is None:
        return acquire()
    result = observation.read_in_session(session, ('oauth_provenance', type(store), key), acquire,
        dependency='authorization', retain=lambda value: value is not None)
    # Neither caller mutations nor a later factory instance may change the
    # private record retained by the prompt owner.
    return detached(result)
