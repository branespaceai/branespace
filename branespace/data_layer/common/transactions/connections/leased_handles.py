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

from asyncio import current_task
from threading import get_ident
from weakref import WeakSet

from branespace.data_layer.common.transactions.connections import ConnectionLease
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class LeaseHandleCleanupError(RuntimeError):
    """Logical cursor cleanup failed; the physical lease is already fenced."""


def _inert_native_value(value, depth=0):
    """Unknown native metadata/results may contain an untracked driver handle."""
    if value is None or type(value) in (bool, int, float, str, bytes):
        return True
    if depth >= 4:
        return False
    if type(value) in (tuple, list):
        return all(_inert_native_value(item, depth + 1) for item in value)
    if type(value) is dict:
        return all(
            _inert_native_value(key, depth + 1) and _inert_native_value(item, depth + 1)
            for key, item in value.items()
        )
    return False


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
        "_native_activity",
        "_observation_identity",
        "_observation_disabled",
        "_open_cursors",
        "_cursor_types",
        "_observation_policy",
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
        object.__setattr__(self, "_native_activity", 0)
        object.__setattr__(self, "_observation_identity", object())
        object.__setattr__(self, "_observation_disabled", lease._transport.observation_exposed)
        object.__setattr__(self, "_open_cursors", 0)
        object.__setattr__(self, "_cursor_types", set())
        object.__setattr__(self, "_observation_policy", None)

    def _require_live(self):
        if self._retired or self._lease.connection is not self._native:
            raise TransactionScopeError("Connection view belongs to an ended storage lease.")

    @property
    def discarded(self):
        return self._lease.discarded

    def native_for_validation(self):
        """Explicit trusted-adapter access, never an inactive-view escape hatch."""
        self._require_live()
        self._disable_observation()
        return self._native

    def _disable_observation(self):
        object.__setattr__(self, "_observation_disabled", True)
        # A returned raw alias can outlive this borrower and a native reset.
        # Only closing the physical transport ends that uncertainty.
        self._lease._transport.observation_exposed = True

    def _activity(self):
        object.__setattr__(self, "_native_activity", self._native_activity + 1)

    def native_observation_key(
        self,
        native_type,
        *,
        implementations=(),
        cursor_factories=(),
        default_cursor_factory=None,
    ):
        """Activity evidence only; never native liveness or authority evidence.

        A typed adapter may retain its session custody observation only while
        this exact borrower has no open cursor, raw exposure or failed call.
        Every native call invalidates the key without interpreting SQL.
        """
        self._require_live()
        if (
            type(self._native) is not native_type
            or self._observation_disabled
            or self._lease._transport.observation_exposed
            or self._open_cursors
            or self._lease.discarded
        ):
            return None
        policy = native_type, implementations, cursor_factories, default_cursor_factory
        if self._observation_policy is None:
            if self._native_activity:
                self._disable_observation()
                return None
            object.__setattr__(self, "_observation_policy", policy)
        elif self._observation_policy != policy:
            self._disable_observation()
            return None
        factories = ()
        if default_cursor_factory is not None:
            factories += (getattr(self._native, default_cursor_factory),)
        if cursor_factories and any(
            not any(factory is admitted for admitted in cursor_factories) for factory in factories
        ):
            self._disable_observation()
            return None
        if implementations:
            classes = {cls for cls, _ in implementations}
            if not self._cursor_types <= classes:
                self._disable_observation()
                return None
            if not self._native_implementations_current():
                return None
        try:
            task = current_task()
        except RuntimeError:
            task = None
        return self._observation_identity, get_ident(), task, self._native_activity

    def _exposed_result(self, result):
        if not self._observation_disabled and not _inert_native_value(result):
            self._disable_observation()
        return result

    def _observe_native_method(self, native, name, value):
        policy = self._observation_policy
        if self._observation_disabled or policy is None or not policy[1]:
            return
        for cls, methods in policy[1]:
            if type(native) is cls:
                if any(
                    name == method
                    and getattr(value, "__func__", None) is original
                    and getattr(value, "__self__", None) is native
                    for method, original in methods
                ):
                    return
                break
        self._disable_observation()

    def _native_implementations_current(self):
        policy = self._observation_policy
        if self._observation_disabled:
            return False
        if policy is not None:
            for cls, methods in policy[1]:
                for name, original in methods:
                    if (
                        getattr(cls, name, None) is not original
                        or cls is policy[0]
                        and (
                            getattr(getattr(self._native, name, None), "__func__", None)
                            is not original
                        )
                    ):
                        self._disable_observation()
                        return False
        return True

    def _invoke_native(self, call, *args, **kwargs):
        self._native_implementations_current()
        self._activity()
        try:
            return call(*args, **kwargs)
        except BaseException:
            self._disable_observation()
            raise
        finally:
            self._activity()

    def _wrap_cursor(self, native):
        for cursor in self._cursors:
            if cursor._native is native:
                return cursor
        cursor = LeaseCursor(self, native)
        self._cursors.add(cursor)
        if not self._observation_disabled:
            self._cursor_types.add(type(native))
        object.__setattr__(self, "_open_cursors", self._open_cursors + 1)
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
        return self._exposed_result(result)

    def __getattr__(self, name):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            value = getattr(self._native, name)
        except BaseException:
            self._disable_observation()
            raise
        # Callable data such as SQLite row_factory/text_factory is metadata,
        # not a bound operation. Preserve its exact identity and semantics.
        if not callable(value) or (
            getattr(value, "__self__", None) is not self._native
            and name not in self._escape_methods
        ):
            return self._exposed_result(value)
        self._observe_native_method(self._native, name, value)

        def invoke(*args, **kwargs):
            self._require_live()
            if name in self._escape_methods:
                self._lease.discard()
            if name == "cursor" and not self._observation_disabled:
                policy = self._observation_policy
                factories = tuple(value for value in (*args, *kwargs.values()) if value is not None)
                if (
                    policy is None
                    or any(
                        not any(factory is admitted for admitted in policy[2])
                        for factory in factories
                    )
                    or policy[3] is not None
                    and not any(
                        getattr(self._native, policy[3]) is admitted for admitted in policy[2]
                    )
                ):
                    self._disable_observation()
            return self._result(
                self._invoke_native(value, *args, **kwargs),
                cursor_result=name in {"cursor", "execute", "executemany", "executescript"},
            )

        return invoke

    def __setattr__(self, name, value):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._resettable_attributes:
            self._lease.discard()
        if not _inert_native_value(value):
            self._disable_observation()
        self._invoke_native(setattr, self._native, name, value)

    def __enter__(self):
        self._require_live()
        return self._result(self._invoke_native(self._native.__enter__))

    def __exit__(self, *exception):
        self._require_live()
        return self._exposed_result(self._invoke_native(self._native.__exit__, *exception))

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
        if self._observation_policy is None:
            self._disable_observation()
        object.__setattr__(self, "_observation_disabled", True)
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
        try:
            value = getattr(self._native, name)
        except BaseException:
            self._connection._disable_observation()
            raise
        if not callable(value) or getattr(value, "__self__", None) is not self._native:
            return self._connection._exposed_result(value)
        self._connection._observe_native_method(self._native, name, value)

        def invoke(*args, **kwargs):
            self._require_live()
            result = self._connection._invoke_native(value, *args, **kwargs)
            return self if result is self._native else self._connection._exposed_result(result)

        return invoke

    def __setattr__(self, name, value):
        self._require_live()
        if name.startswith("_"):
            raise AttributeError(name)
        if not _inert_native_value(value):
            self._connection._disable_observation()
        self._connection._invoke_native(setattr, self._native, name, value)

    def __iter__(self):
        self._require_live()
        return self

    def __next__(self):
        self._require_live()
        connection = self._connection
        connection._native_implementations_current()
        connection._activity()
        try:
            return connection._exposed_result(next(self._native))
        except StopIteration:
            raise
        except BaseException:
            connection._disable_observation()
            raise
        finally:
            connection._activity()

    def __enter__(self):
        self._require_live()
        enter = getattr(self._native, "__enter__", None)
        if enter is None:
            return self
        result = self._connection._invoke_native(enter)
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
            result = self._connection._invoke_native(native_exit, *exception)
        except BaseException:
            if self._connection._cursor_context_closes:
                self._connection._lease.cleanup_failed()
            raise
        if self._connection._cursor_context_closes:
            object.__setattr__(self, "_closed", True)
            self._connection._cursors.discard(self)
            object.__setattr__(
                self._connection, "_open_cursors", self._connection._open_cursors - 1
            )
        return self._connection._exposed_result(result)

    def _close_native(self):
        if self._closed:
            return
        object.__setattr__(self, "_closed", True)
        self._connection._cursors.discard(self)
        try:
            self._connection._invoke_native(self._native.close)
        except BaseException:
            self._connection._lease.cleanup_failed()
            raise
        finally:
            object.__setattr__(
                self._connection, "_open_cursors", self._connection._open_cursors - 1
            )

    def close(self):
        self._connection._require_live()
        self._close_native()
