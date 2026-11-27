"""Disposable native-like handles; no database, secrets, or external effects."""

from contextlib import contextmanager, nullcontext
from threading import Lock
from unittest.mock import Mock

from branespace.data_layer.common.transactions.connections import ConnectionOwner


class NativeHandle:
    def __init__(self, factory, profile, binding):
        self.factory, self.profile, self.binding = factory, profile, binding
        self.close_calls, self.closed, self.fail_close = 0, False, False

    def close(self):
        with self.factory.lock:
            self.close_calls += 1
            if self.fail_close:
                raise OSError("private driver cleanup details")
            self.closed = True
            self.factory.live -= 1


class Transports:
    def __init__(self, *, wait_timeout=2.0, root_capacity=2):
        self.lock = Lock()
        self.binding = ("selected-store", "credential-generation-1")
        self.handles = []
        self.live, self.peak = 0, 0
        self.fail_open = False
        self.on_open = None
        self.owner = ConnectionOwner(
            binding=lambda: self.binding,
            opener=self.open,
            wait_timeout=wait_timeout,
            root_capacity=root_capacity,
        )

    @contextmanager
    def open(self, profile, binding):
        if self.fail_open:
            raise OSError("private driver open details")
        with self.lock:
            handle = NativeHandle(self, profile, binding)
            self.handles.append(handle)
            self.live += 1
            self.peak = max(self.peak, self.live)
        try:
            if self.on_open is not None:
                self.on_open()
            yield handle
        finally:
            handle.close()


def wait_state(owner, predicate):
    with owner._condition:
        if not owner._condition.wait_for(lambda: predicate(owner.state()), timeout=1.0):
            raise AssertionError("Resource owner did not reach the expected bounded state")


def assert_standalone_recovery_cleanup(case, open_session, logger_name):
    """An outer handled error cannot own this new operation's cleanup outcome."""
    for close_error in (None, OSError("fixture close failed"), KeyboardInterrupt()):
        with case.subTest(close_error=type(close_error).__name__):
            try:
                raise RuntimeError("fixture outer handled failure")
            except RuntimeError as ambient:
                expectation = (
                    nullcontext()
                    if close_error is None
                    else case.assertLogs(logger_name, level="WARNING")
                    if isinstance(close_error, Exception)
                    else case.assertRaises(KeyboardInterrupt)
                )
                with expectation, open_session(close_error) as (receipt, closed):
                    pass
                closed.assert_called_once()
                case.assertEqual(receipt.confirmed, close_error is None)
                case.assertFalse(hasattr(ambient, "__notes__"))
    primary = ValueError("fixture operation failed")
    try:
        raise RuntimeError("fixture outer handled failure")
    except RuntimeError as ambient:
        with (
            case.assertRaises(ValueError) as caught,
            open_session(OSError("fixture close failed")) as (_, closed),
        ):
            raise primary from None
        case.assertIs(caught.exception, primary)
        case.assertTrue(primary.__notes__)
        case.assertFalse(hasattr(ambient, "__notes__"))
        closed.assert_called_once()


def assert_provider_cleanup_boundary(case, open_session, *, read_error=None):
    """Fault the real driver close, not a receipt after its factory returns."""
    from branespace.kernel.ports.substrate.transactions import (
        TransactionOutcomeUnknownError,
        TransactionScopeError,
    )

    for entry in ("session", "phase_session"):
        for readonly in (True, False):
            with case.subTest(entry=entry, readonly=readonly, clean=True):
                with open_session(entry, readonly) as (session, _):
                    pass
                case.assertTrue(session._fact_cleanup_receipt.confirmed)
            for primary in (None, ValueError("body failure"), KeyboardInterrupt()):
                with case.subTest(entry=entry, readonly=readonly, primary=type(primary).__name__):
                    expected = (
                        type(primary)
                        if primary is not None
                        else (
                            (read_error or TransactionScopeError)
                            if readonly
                            else TransactionOutcomeUnknownError
                        )
                    )
                    with (
                        case.assertRaises(expected) as caught,
                        open_session(entry, readonly) as (session, fail_close),
                    ):
                        fail_close()
                        if primary is not None:
                            raise primary
                    case.assertFalse(session._fact_cleanup_receipt.confirmed)
                    if primary is not None:
                        case.assertIs(caught.exception, primary)


class MySQLTestConnection:
    def __init__(self):
        self.server_status = 2
        self.close_calls = Mock()
        self.cursor_calls = Mock(side_effect=AssertionError("Unexpected driver call"))

    def get_autocommit(self):
        return True

    def close(self):
        return self.close_calls()

    def cursor(self, *args, **kwargs):
        return self.cursor_calls(*args, **kwargs)
