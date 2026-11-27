"""Adapter-owned transaction observations; no domain policy or authority."""

from contextlib import contextmanager
from operator import is_, itemgetter
from threading import get_ident

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class ImplementationBindings(tuple):
    """Immutable selectors for code, with no transaction or application values."""

    def __new__(cls, bindings):
        original = super().__new__(cls, bindings)
        groups = {}
        for namespace, name, expected in original:
            _, names, values = groups.setdefault(id(namespace), (namespace, [], []))
            names.append(name)
            values.append(expected)
        original._groups = tuple(
            (namespace, itemgetter(*names), tuple(values))
            for namespace, names, values in groups.values()
        )
        return original

    def current(self):
        try:
            for namespace, read, expected in self._groups:
                values = read(namespace)
                if len(expected) == 1:
                    if values is not expected[0]:
                        return False
                elif not all(map(is_, values, expected, strict=True)):
                    return False
        except KeyError:
            return False
        return True


class AtomicCommands:
    @contextmanager
    def atomic_write_command(self, scope):
        if scope is None or scope is not self._scope or not _owns_writer(self, scope):
            raise TransactionScopeError("An indivisible command needs its active writer.")
        previous = getattr(scope, "_command_depth", 0)
        if previous < 0:
            raise TransactionScopeError("An earlier command failed in this writer.")
        scope._command_depth = previous + 1
        try:
            yield
        except BaseException:
            scope._command_depth = -1
            raise
        finally:
            if scope._command_depth >= 0:
                scope._command_depth = previous

    def require_command_success(self, scope):
        if getattr(scope, "_command_depth", 0) != 0:
            raise TransactionScopeError("An indivisible command did not complete.")


def _owns_writer(manager, scope):
    # SQLite's opaque capability predates the public attribute spelling used
    # by the four network adapters. Native entry and exit checks still belong
    # to those managers.
    return (
        getattr(scope, "manager", getattr(scope, "_manager", None)) is manager
        and getattr(scope, "connection", getattr(scope, "_connection", None)) is manager._connection
        and getattr(scope, "thread_id", getattr(scope, "_thread_id", None)) == get_ident()
        and getattr(scope, "outcome", getattr(scope, "_outcome", None)) == "active"
        and not manager._uncertain
        and not getattr(manager, "_retired", False)
    )


@contextmanager
def operation_fragment(manager, savepoint):
    scope = getattr(manager, "_scope", None)
    if scope is None or not getattr(scope, "_command_depth", 0) or not _owns_writer(manager, scope):
        with savepoint():
            yield
        return
    if scope._command_depth < 0:
        raise TransactionScopeError("A failed command requires rollback.")
    try:
        yield
    except BaseException:
        # A caller catching the exception must never commit a partial graph.
        scope._command_depth = -1
        raise


@contextmanager
def poison_failed_fragment(phase):
    """A fixed adapter fragment's failure permanently aborts its enclosing owner."""
    phase.require_scope(phase.scope)
    try:
        yield
    except BaseException:
        phase.close()
        raise
    phase.require_scope(phase.scope)
