"""One fixed fresh Memory SELECT; no callback, retained clock or handle export."""

from copy import copy
from threading import get_ident

from branespace.data_layer.common.agent_custody.memory_currentness.read import _acquire
from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_readers import (
    FactComponents,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.memory.currentness import MemoryParticipantFactsRequest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_CONTEXT = (
    "CONNECTION_ID() AS single_connection",
    "DATABASE() AS single_database",
    "CURRENT_USER() AS single_principal",
    "CURRENT_ROLE() AS single_roles",
    "@@session.autocommit AS single_autocommit",
    "@@session.transaction_isolation AS single_isolation",
    "IS_USED_LOCK(SHA2(CONCAT('branespace:',DATABASE(),':initialization'),256)) AS single_maintenance",
)
_CONTEXT_NAMES = tuple(field.rpartition(" AS ")[2] for field in _CONTEXT)


def eligible(provider):
    from branespace.data_layer.mysql.agents.composition.provider import (
        MySQLConversationProofProvider,
    )

    return (
        type(provider) is MySQLConversationProofProvider
        and type(provider.resources) is MySQLRuntimeConnections
        and type(provider.expected_revision) is CoreStorageRevision
    )


class _OneProgram:
    def __init__(self, base, connection, destination):
        if (
            type(base) is not FactComponents
            or base.dialect != "mysql"
            or base.storage_acquire is not None
        ):
            raise TransactionScopeError("Single Memory program requires exact MySQL components.")
        self._base, self._connection, self._destination = base, connection, destination
        self._used = False

    def read(self, connection, sql, values):
        if self._used or connection is not self._connection:
            raise TransactionScopeError("Single Memory program cannot dispatch again.")
        self._used = True
        expected_id = connection.thread_id()
        # Only the existing bounded Memory WITH reaches this private reader.
        # Admission, payload and native context share this statement's cut.
        records = self._base.read(
            connection, "SELECT fact.*, " + ",".join(_CONTEXT) + " FROM (" + sql + ") fact", values
        )
        if not records:
            raise TransactionScopeError("Single Memory program lacks admission evidence.")
        expected = (
            expected_id,
            self._destination.database,
            self._destination.user + "@" + self._destination.account_host,
            "NONE",
            1,
            "REPEATABLE-READ",
            None,
        )
        result = []
        for record in records:
            row = dict(record)
            context = tuple(row.pop(name, object()) for name in _CONTEXT_NAMES)
            if context != expected or type(context[0]) is not int or type(context[4]) is not int:
                raise TransactionScopeError("Single Memory program context differs.")
            result.append(row)
        if connection.thread_id() != expected_id:
            raise TransactionScopeError("Single Memory program connection changed.")
        return tuple(result)


def acquire(provider, request):
    if not eligible(provider):
        raise TransactionScopeError("Single Memory program requires exact selected owners.")
    if type(request) is not MemoryParticipantFactsRequest:
        raise ValueError("Memory facts require exact participant selectors.")
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    revision, destination, resources = (
        provider.expected_revision,
        provider.destination,
        provider.resources,
    )
    base = resources.fact_retention.components("mysql", lambda: installed_fact_components("mysql"))
    with provider.phase_session(readonly=True, expected_history=history) as owner:
        if (
            type(owner) is not DeferredStorageSession
            or owner._closed
            or owner._entered
            or owner._used
            or owner._refresh_only
            or owner._source_only
            or owner._resource_only
            or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Single Memory program requires a fresh owner.")
        session = owner._session
        connection, transactions = session._connection, session.transactions
        if (
            type(transactions) is not MySQLUnitOfWork
            or transactions._connection is not connection
            or transactions._storage_phase is not None
            or session._expected_history != history
            or session._expected_revision != revision
        ):
            raise TransactionScopeError("Single Memory program selected custody differs.")
        transactions._require_idle()
        proof, thread = session._idle_proof, get_ident()
        owner._entered = owner._used = True
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            components = copy(base)
            components.read = _OneProgram(base, connection, destination).read
            result = _acquire(session, request, components)
            if (
                session._connection is not connection
                or session.transactions is not transactions
                or transactions._connection is not connection
                or owner._closed
                or get_ident() != thread
                or session._expected_history != history
                or session._expected_revision != revision
            ):
                raise TransactionScopeError("Single Memory program replaced its original owner.")
            transactions._require_idle()
            session._require_read_participants()
            if proof is not None:
                proof.settle_snapshot()
        except BaseException:
            transactions._retire_observation()
            if proof is not None:
                proof.fail()
            raise
        finally:
            owner._entered = False
    if session._fact_cleanup_receipt.confirmed is not True:
        raise TransactionScopeError("Single Memory program cleanup is unconfirmed.")
    return detached(result)
