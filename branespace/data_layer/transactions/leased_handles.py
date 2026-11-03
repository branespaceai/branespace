"""Adapter-private connection/cursor lifetimes over an unchanged pooled object.

Every repository for a logical checkout shares one LeaseConnection. Captured
methods and cursor operations recheck the exact live lease and its thread; a
retired view cannot reach a newly admitted borrower of the same transport.
Cursors are weakly tracked so temporary results retain normal native lifetime
(including SQLite RETURNING statement finalization before COMMIT).

This is not a generic native-object sandbox. Noncursor driver metadata/results
are returned as supplied, after checking the access. Trusted adapter validation
may explicitly unwrap a live view. Business ports must materialize their DTOs,
never export driver objects. Adapter-declared escape methods force discard when
they create resources or state that the adapter cannot safely reset.
Connection setters also force discard unless their exact names are declared
resettable by the adapter's proven return path; cursor state dies with its cursor.

Native cursor context semantics are preserved. Adapters declare whether their
native cursor context closes it; pyodbc contexts retain cursors and must set
cursor_context_closes=False. SQLite cursors have no native context protocol,
so their facade context closes the cursor. Connection contexts delegate native
transaction semantics and never imply lease return or reuse attestation.
"""

from weakref import WeakSet

from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .connections import ConnectionLease


class LeaseHandleCleanupError(RuntimeError):
    """Logical cursor cleanup failed; the physical lease is already fenced."""


class LeaseConnection:
    __slots__ = (
        "_lease",
        "_native",
        "_retired",
        "_cursors",
        "_on_close",
        "_escape_methods",
        "_cursor_context_closes",
        "_resettable_attributes",
    )

    def __init__(
        self,
        lease,
        *,
        on_close=None,
        escape_methods=(),
        cursor_context_closes=True,
        resettable_attributes=(),
    ):
        if type(lease) is not ConnectionLease:
            raise TypeError("A connection facade requires its exact physical lease.")
        if on_close is not None and not callable(on_close):
            raise TypeError("Native close override must be callable.")
        if type(cursor_context_closes) is not bool:
            raise TypeError("Cursor context closure must be an explicit boolean.")
        names = frozenset(escape_methods)
        resettable = frozenset(resettable_attributes)
        if any(
            type(name) is not str or not name or name.startswith("_") for name in names | resettable
        ):
            raise ValueError("Escape method declarations must be adapter method names.")
        object.__setattr__(self, "_lease", lease)
        object.__setattr__(self, "_native", lease.connection)
        object.__setattr__(self, "_retired", False)
        object.__setattr__(self, "_cursors", WeakSet())
        object.__setattr__(self, "_on_close", on_close)
        object.__setattr__(self, "_escape_methods", names)
        object.__setattr__(self, "_cursor_context_closes", cursor_context_closes)
        object.__setattr__(self, "_resettable_attributes", resettable)

    def _require_live(self):
        if self._retired or self._lease.connection is not self._native:
            raise TransactionScopeError("Connection view belongs to an ended storage lease.")

    @property
    def discarded(self):
        return self._lease.discarded

    def native_for_validation(self):
        """Explicit trusted-adapter access, never an inactive-view escape hatch."""
        self._require_live()
        return self._native

    def _wrap_cursor(self, native):
        for cursor in self._cursors:
            if cursor._native is native:
                return cursor
        cursor = LeaseCursor(self, native)
        self._cursors.add(cursor)
        return cursor

    def _result(self, result, *, cursor_result=False):
        if result is self._native:
            return self
        if (
            cursor_result
            and callable(getattr(result, "fetchone", None))
            and callable(getattr(result, "close", None))
        ):
            return self._wrap_cursor(result)
        return result

    def __getattr__(self, name):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(self._native, name)
        # Callable data such as SQLite row_factory/text_factory is metadata,
        # not a bound operation. Preserve its exact identity and semantics.
        if not callable(value) or (
            getattr(value, "__self__", None) is not self._native
            and name not in self._escape_methods
        ):
            return value

        def invoke(*args, **kwargs):
            self._require_live()
            if name in self._escape_methods:
                self._lease.discard()
            return self._result(
                value(*args, **kwargs),
                cursor_result=name in {"cursor", "execute", "executemany", "executescript"},
            )

        return invoke

    def __setattr__(self, name, value):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._resettable_attributes:
            self._lease.discard()
        setattr(self._native, name, value)

    def __enter__(self):
        self._require_live()
        return self._result(self._native.__enter__())

    def __exit__(self, *exception):
        self._require_live()
        return self._native.__exit__(*exception)

    def close(self):
        """Revoke this logical connection; only its owner closes the transport."""
        self._require_live()
        self._lease.discard()
        self.retire()
        if self._on_close is not None:
            try:
                self._on_close(self._native)
            except BaseException:
                self._lease.cleanup_failed()
                raise

    def retire(self):
        """Revoke first, then close remaining cursors before physical reuse."""
        if self._retired:
            return
        self._require_live()
        object.__setattr__(self, "_retired", True)
        failed = False
        for cursor in tuple(self._cursors):
            try:
                cursor._close_native()
            except BaseException:
                failed = True
        if failed:
            raise LeaseHandleCleanupError(
                "Storage cursor cleanup could not be confirmed."
            ) from None


class LeaseCursor:
    __slots__ = ("_connection", "_native", "_closed", "__weakref__")

    def __init__(self, connection, native):
        object.__setattr__(self, "_connection", connection)
        object.__setattr__(self, "_native", native)
        object.__setattr__(self, "_closed", False)

    def _require_live(self):
        self._connection._require_live()
        if self._closed:
            raise TransactionScopeError("Cursor view belongs to an ended storage lease.")

    @property
    def connection(self):
        self._require_live()
        return self._connection

    def __getattr__(self, name):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(self._native, name)
        if not callable(value) or getattr(value, "__self__", None) is not self._native:
            return value

        def invoke(*args, **kwargs):
            self._require_live()
            result = value(*args, **kwargs)
            return self if result is self._native else result

        return invoke

    def __setattr__(self, name, value):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        setattr(self._native, name, value)

    def __iter__(self):
        self._require_live()
        return self

    def __next__(self):
        self._require_live()
        return next(self._native)

    def __enter__(self):
        self._require_live()
        enter = getattr(self._native, "__enter__", None)
        if enter is None:
            return self
        result = enter()
        return (
            self if result is self._native else self._connection._result(result, cursor_result=True)
        )

    def __exit__(self, *exception):
        self._require_live()
        native_exit = getattr(self._native, "__exit__", None)
        if native_exit is None:
            try:
                self.close()
            except BaseException:
                if exception[0] is None:
                    raise
            return False
        try:
            result = native_exit(*exception)
        except BaseException:
            if self._connection._cursor_context_closes:
                self._connection._lease.cleanup_failed()
            raise
        if self._connection._cursor_context_closes:
            object.__setattr__(self, "_closed", True)
            self._connection._cursors.discard(self)
        return result

    def _close_native(self):
        if self._closed:
            return
        object.__setattr__(self, "_closed", True)
        self._connection._cursors.discard(self)
        try:
            self._native.close()
        except BaseException:
            self._connection._lease.cleanup_failed()
            raise

    def close(self):
        self._connection._require_live()
        self._close_native()
