"""Shared checks for native managed namespace snapshots and admission."""

from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp


def initialize_runtime(
    self,
    runtime,
    expected_store_id,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
):
    self._runtime = runtime
    self.expected_store_id = expected_store_id
    self.expected_identity = expected_identity
    self.expected_revision = expected_revision
    self.expected_history = expected_history
    self._custody_failed = False


def checked_namespace_state(current, history, schema_checksum):
    if (
        current is None
        or (current["store_id"], current["history_id"])
        != (history.identity.store_id, history.history_id)
        or current["schema_checksum"] != schema_checksum
    ):
        raise NamespaceAdmissionError("Managed namespace identity or schema is unavailable.")
    return NamespaceStamp(
        current["store_id"], current["history_id"], current["generation"]
    ), current["phase"]


def admission(self, session):
    return self._admission(session)


def _fixed_admission(self, session, acquisition):
    return self._admission(session, acquisition)


def validate_transaction(self, session, scope):
    self._validate_transaction(session, scope)


def _fixed_validate_transaction(self, session, scope, acquisition):
    self._validate_transaction(session, scope, acquisition)


def transaction_admission_state(self, session, acquisition):
    if acquisition is not None:
        from branespace.data_layer.common.agent_custody.managed.namespace import (
            fixed_namespace_state,
        )

        return fixed_namespace_state(acquisition, self, session)
    return self._namespace._state(session._connection, transactions=session.transactions)


def connection_admission_state(self, session, acquisition):
    if acquisition is not None:
        from branespace.data_layer.common.agent_custody.managed.namespace import (
            fixed_namespace_state,
        )

        return fixed_namespace_state(acquisition, self, session)
    return self._namespace._state(session._connection)


def require_service_scope(self, session, scope, acquisition):
    if id(session._connection) not in self._admitted_connections:
        raise NamespaceAdmissionError("Current authority requires active managed admission.")
    if acquisition is None:
        session.require_participants(scope)
    else:
        session._require_read_participants()
        session.transactions.require_active_for_connection(scope, connection=session._connection)


def require_operator_open(self):
    if self._closed:
        raise NamespaceAdmissionError("Managed operator handle is closed.")


def require_operator_scope(self, session, scope):
    self._require_open()
    if id(session._connection) not in self._admitted_connections:
        raise NamespaceAdmissionError("Current authority requires active operator admission.")
    session.require_participants(scope)
