"""Exact native namespace acquisition used only by the fixed managed owner."""

from threading import get_ident

from branespace.data_layer.transactions.phase import require_observation
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp


class ManagedNamespaceAcquisition:
    """Private bounded acquisition, not a caller callback or retained admission."""

    def __init__(self, components, handle, session, request):
        names = {
            "sqlite": "SQLiteManagedService", "postgresql": "PostgreSQLManagedService",
            "mysql": "MySQLManagedService", "oracle": "OracleManagedService",
            "sqlserver": "SQLServerManagedService",
        }
        if type(handle) is not getattr(components.namespace, names[components.dialect]):
            raise NamespaceAdmissionError("Managed inspection requires its native service handle.")
        if handle.stamp != request.namespace:
            raise NamespaceAdmissionError("Managed inspection belongs to a different generation.")
        self.components, self.handle, self.session, self.request = components, handle, session, request
        self.thread, self.closed, self.observation = get_ident(), False, None

    def require(self, handle, session):
        if (type(self) is not ManagedNamespaceAcquisition or self.closed
                or handle is not self.handle or session is not self.session
                or self.thread != get_ident() or handle.stamp != self.request.namespace):
            raise NamespaceAdmissionError("Managed fixed entry has lost its owner.")
        native, history = handle._namespace, self.request.expected_history
        if (getattr(handle, "_closed", False) or getattr(native, "_custody_failed", False)
                or native.expected_store_id != history.identity.store_id
                or getattr(native, "expected_identity", None) not in (None, history.identity)
                or getattr(native, "expected_history", None) not in (None, history)):
            raise NamespaceAdmissionError("Managed fixed entry differs from its service binding.")

    def require_live(self):
        self.require(self.handle, self.session)
        if self.components.dialect == "sqlite":
            self.handle._owner.require_active()
        else:
            self.handle._require_owner()

    def require_runtime_guard(self, handle, session):
        """Keep the stronger SQLite phase authorizer installed by its owner."""
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        self.require(handle, session)
        transactions = session.transactions
        if (self.components.dialect != "sqlite" or type(transactions) is not SQLiteUnitOfWork
                or transactions._connection is not session._connection or transactions._retired):
            raise NamespaceAdmissionError("Managed fixed entry has no native runtime guard.")
        if not transactions._phase_guard_active:
            # The callback-bearing entry retains the ordinary runtime profile
            # and its legitimate generic savepoints. Attest that exact lease;
            # never replace its authorizer or claim a closed-command profile.
            self.components.namespace._require_runtime_guard(session._connection)
        elif (transactions._phase_guard is None
                or transactions._phase_guard_thread != get_ident()):
            raise NamespaceAdmissionError("Managed fixed entry has no native phase guard.")

    def observe(self, handle, session):
        self.require(handle, session)
        components, history = self.components, self.request.expected_history
        facts = components.facts
        part = self._parts()
        if facts.storage_acquire is None:
            sql, values = statement((facts.storage_parts(expected_history=history, cursor=None), part),
                dialect=components.dialect, maximum_rows=4096)
            records = components.read(session._connection, sql, values)
        else:
            # Oracle's storage owner has a native staged acquisition. Preserve
            # and count each actual query; do not disguise it as one statement.
            records = facts.storage_acquire(
                read=lambda sql, values: components.read(session._connection, sql, values),
                expected_history=history, cursor=None,
            )
            sql, values = statement((part,), dialect=components.dialect, maximum_rows=2)
            records = (*records, *components.read(session._connection, sql, values))
        namespace = [row for row in records if row["record_role"] == "managed_namespace"]
        core = tuple(row for row in records if row["record_role"] != "managed_namespace")
        observation = facts.storage_decode(core, expected_identity=history.identity,
            expected_revision=session._expected_revision, expected_history=history, cursor=None)
        require_observation(observation, identity=history.identity,
            revision=session._expected_revision, history=history)
        if len(namespace) != 1:
            raise NamespaceAdmissionError("Managed namespace identity is unavailable.")
        row = namespace[0]
        if (row["record_key"] != "1" or row["record_position"] != 1
                or row["managed_schema_checksum"] != components.namespace.SCHEMA_CHECKSUM
                or (row["managed_store_id"], row["managed_history_id"]) != (
                    history.identity.store_id, history.history_id)):
            raise NamespaceAdmissionError("Managed namespace identity is unavailable.")
        stamp = NamespaceStamp(row["managed_store_id"], row["managed_history_id"],
            row["managed_generation"])
        self.observation = observation
        return stamp, row["managed_phase"]

    def _parts(self):
        fields = ("store_id", "history_id", "generation", "phase", "schema_checksum")
        sql = self.components.limit(
            "SELECT * FROM managed_namespace_history ORDER BY revision DESC", 1
        )
        return (
            ["managed_namespace_current AS (" + sql + ")"],
            ["SELECT 'managed_namespace' AS record_role,'1' AS record_key,"
             "1 AS record_position FROM managed_namespace_current"],
            ["mn." + name + " AS managed_" + name for name in fields],
            ["LEFT JOIN managed_namespace_current mn ON k.record_role='managed_namespace'"],
            {},
        )

    def close(self):
        self.closed, self.observation = True, None


def fixed_namespace_state(acquisition, handle, session):
    if type(acquisition) is not ManagedNamespaceAcquisition:
        raise NamespaceAdmissionError("Managed namespace acquisition is unavailable.")
    return acquisition.observe(handle, session)
