"""Exact SQLite validation through an active adapter-owned logical lease."""

import sqlite3

from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _SQLiteRuntimeLease(LeaseConnection):
    """Private facade issued with the selected SQLite owner's runtime guard."""

    __slots__ = ("_writer_settings",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        object.__setattr__(self, "_writer_settings", None)

    def _offer_writer_settings(self, filename, timeout_ms):
        """The pool publishes only its just-applied, guarded connection settings."""
        self.require_runtime_profile()
        object.__setattr__(self, "_writer_settings", (filename, timeout_ms))

    def _invalidate_writer_settings(self):
        object.__setattr__(self, "_writer_settings", None)

    def _take_writer_settings(self):
        """Transfer once to the native transaction guard; never revive old facts."""
        self._require_live()
        settings = None if self.discarded else self._writer_settings
        self._invalidate_writer_settings()
        return settings

    def require_runtime_profile(self):
        self._require_live()
        if self.discarded:
            raise TransactionScopeError("The SQLite runtime lease has escaped its profile.")


def native_sqlite_connection(connection):
    """Unwrap only the exact live facade; never broaden native type admission.

    Repositories retain the facade for every operation. This accessor exists
    solely for native identity/type validation and native-only authorizer APIs.
    Generic test/caller participants retain their existing validation behavior.
    """
    if type(connection) in (LeaseConnection, _SQLiteRuntimeLease):
        native = connection.native_for_validation()
        if type(native) is not sqlite3.Connection:
            raise TransactionScopeError("The SQLite lease has a foreign native participant.")
        return native
    return connection
