"""In-memory port doubles for callback semantics; RunStorage issues real phases.

These fixtures test callback ordering and failure classification. Native storage,
admission, concurrent writers and lease cleanup are covered by integration tests.
"""

from contextlib import contextmanager
from types import SimpleNamespace

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScope


class MemoryCallbackStorageFixture:
    def __init__(self, ledger):
        identity = CoreStoreIdentity(
            "00000000-0000-4000-8000-000000000011",
            "00000000-0000-4000-8000-000000000012",
            "00000000-0000-4000-8000-000000000013",
            "0" * 64,
        )
        self.history = CoreHistoryAdmission(identity, identity.history_id)
        self.ledger = ledger

    def session(self, **options):
        raise AssertionError("Callback fixture must acquire an explicit Run phase")

    @contextmanager
    def phase_session(self, *, expected_history, readonly=False):
        assert expected_history == self.history
        owner = _MemoryPhase(self.ledger, self.history, readonly)
        try:
            yield owner
        finally:
            assert owner.scope is None and not owner.reading
            owner.session._fact_cleanup_receipt.confirmed = True


class _MemoryPhase:
    def __init__(self, ledger, history, readonly):
        self.ledger, self.history, self.readonly = ledger, history, readonly
        self.scope = self.rolled_back = None
        self.reading = False
        self.session = SimpleNamespace(
            transactions=self,
            events=ledger,
            relations=ledger,
            brane_commands=ledger,
            history=SimpleNamespace(require_current=self.require_history),
            require_participants=self.require_active,
            require_participant_lifetime=self.require_active,
            require_coherent_read=self.require_coherent_read,
            _fact_cleanup_receipt=SimpleNamespace(confirmed=False),
        )

    def require_history(self, expected, *, scope):
        assert expected == self.history and scope is self.scope
        return self.history

    def require_active(self, scope):
        assert scope is not None and scope is self.scope

    def require_coherent_read(self):
        assert self.reading and self.scope is None

    def require_rolled_back(self, scope):
        assert scope is not None and scope is self.rolled_back

    @contextmanager
    def admitted_transaction(self):
        assert not self.readonly and self.scope is None
        before = self.ledger.events.copy(), self.ledger.relations.copy()
        self.scope = TransactionScope()
        try:
            yield self.session, self.scope, self.history
        except BaseException:
            self.ledger.events, self.ledger.relations = before
            self.rolled_back = self.scope
            raise
        finally:
            self.scope = None

    @contextmanager
    def admitted_read(self):
        assert self.readonly and not self.reading
        self.reading = True
        try:
            yield self.session, self.history
        finally:
            self.reading = False
