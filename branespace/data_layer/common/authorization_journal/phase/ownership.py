"""Logical fixed refresh owner; only immutable query selectors survive a phase."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import get_ident

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from .closed import _reader


def pinned_provider(provider, expected_history):
    """Capture caller-owned history on this adapter; share the same native owner."""
    history = read_history_pin(provider.expected_history, expected_history)
    if history == provider.expected_history:
        return provider
    return replace(provider, expected_history=history)


def native_refresh_session(provider, *, readonly=False, wait_for_locks=True, expected_history=None):
    provider = pinned_provider(provider, expected_history)

    @contextmanager
    def native_phase():
        with provider.phase_session(readonly=readonly, wait_for_locks=wait_for_locks) as owner:
            owner.restrict_to_oauth_refresh()
            yield owner

    return logical_refresh_session(native_phase)


@dataclass(frozen=True, slots=True)
class _Selectors:
    pins: tuple
    dialect: str
    namespace: object
    coordinate: tuple | None
    roots: object
    planned: tuple | None

    @classmethod
    def capture(cls, reader):
        return cls(
            reader._pins,
            reader._components.dialect,
            reader._components.namespace_pin,
            reader._coordinate,
            reader._roots,
            reader._planned,
        )

    def bind(self, reader):
        if (
            reader._pins != self.pins
            or reader._components.dialect != self.dialect
            or reader._components.namespace_pin != self.namespace
        ):
            raise TransactionScopeError("Refresh phase belongs to another selected destination.")
        reader._coordinate, reader._roots, reader._planned = (
            self.coordinate,
            self.roots,
            self.planned,
        )


class LogicalRefreshSession:
    """Each fixed command borrows and retires its own adapter/native owner."""

    __slots__ = ("_factory", "_selectors", "_closed", "_busy", "_thread")

    def __init__(self, factory):
        self._factory, self._selectors = factory, None
        self._closed = self._busy = False
        self._thread = get_ident()

    def _require_idle(self):
        if self._closed or self._busy or self._thread != get_ident():
            raise TransactionScopeError("Logical refresh owner is unavailable or active.")

    @contextmanager
    def _borrow(self, *, writer=False):
        self._require_idle()
        self._busy = True
        try:
            with self._factory() as owner:
                if type(owner) is not DeferredStorageSession or not owner._refresh_only:
                    raise TransactionScopeError("Refresh factory did not supply its fixed owner.")
                reader = _reader(owner)
                if self._selectors is not None:
                    self._selectors.bind(reader)
                yield owner
                selectors = _Selectors.capture(reader)
                if self._closed:
                    raise TransactionScopeError("Logical refresh owner closed during its phase.")
                session = owner._session
            # A failed native exit cannot publish even immutable query selections.
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                self.close()
                if writer:
                    raise TransactionOutcomeUnknownError(
                        "Refresh writer cleanup was not confirmed."
                    )
                raise AuthorizationCeremonyUnavailable
            self._selectors = selectors
        except TransactionOutcomeUnknownError:
            self.close()
            raise
        finally:
            self._busy = False

    def read_oauth_refresh_current(self, request):
        with self._borrow() as owner:
            return owner.read_oauth_refresh_current(request)

    def execute_oauth_refresh_transition(self, request, *, environment, confirm=None):
        with self._borrow(writer=True) as owner:
            return owner.execute_oauth_refresh_transition(
                request, environment=environment, confirm=confirm
            )

    def share_oauth_refresh_selectors(self, other):
        self._require_idle()
        if type(other) is not LogicalRefreshSession or other is self:
            raise TransactionScopeError("Refresh selectors require another logical owner.")
        other._require_idle()
        if self._selectors is not None and self._selectors != other._selectors:
            raise TransactionScopeError("Refresh selectors cannot replace an existing selection.")
        self._selectors = other._selectors

    def close(self):
        self._closed = True
        self._selectors = None


@contextmanager
def logical_refresh_session(factory):
    owner = LogicalRefreshSession(factory)
    try:
        yield owner
    finally:
        owner.close()
