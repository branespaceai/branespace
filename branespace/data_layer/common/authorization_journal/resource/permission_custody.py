"""Adapter-owned permission evidence custody for existing native callback scopes."""

from contextlib import contextmanager
from dataclasses import dataclass
from weakref import ref

from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

_UNAVAILABLE = "Current permission facts are unavailable."


@dataclass(frozen=True, slots=True)
class _WriterOrigin:
    phase: object
    session_id: int
    scope_id: int
    witness: object


def writer_origin(session):
    phase = session.transactions._storage_phase
    if type(phase) is not StorageObservationPhase or phase.scope is None:
        return None
    # Capture the already admitted baseline, without another native query.
    # The consumer must still compare its original checkpoint and fresh witness.
    return _WriterOrigin(ref(phase), id(session), id(phase.scope), phase._accepted[1])


def require_writer_origin(facts, *, session, scope, checkpoint):
    origin = facts._writer_origin
    phase = session.transactions._storage_phase
    if (
        type(origin) is not _WriterOrigin
        or origin.phase() is not phase
        or id(session) != origin.session_id
        or id(scope) != origin.scope_id
        or type(checkpoint) is not tuple
        or len(checkpoint) != 2
        or checkpoint[0] is not phase
        or checkpoint[1] != origin.witness
    ):
        raise PermissionGrantReadError(_UNAVAILABLE)


@dataclass(frozen=True, slots=True)
class PermissionFacts:
    _facts: object
    _lifetime: object

    def require_issued(self):
        self._facts.require_issued()
        self._lifetime.finish()

    @property
    def history(self):
        return self._facts.history

    @property
    def permissions(self):
        return self._facts.permissions

    def require_permissions_selector(self, caller, capability):
        self._facts.require_permissions_selector(caller, capability)

    def require_runtime_cursor(self, cursor):
        self._facts.require_runtime_cursor(cursor)


@dataclass(frozen=True, slots=True)
class _ReadLifetime:
    facts: object
    phase: object

    def finish(self):
        phase = self.phase
        if (
            type(phase) is not StorageObservationPhase
            or phase.scope is not None
            or self.facts.storage_observation is not phase.observation
            or phase.session.transactions._storage_phase is not phase
        ):
            raise PermissionGrantReadError(_UNAVAILABLE)
        phase.finish()


class _WriterLifetime:
    """The original acquisition checkpoint cannot become a later baseline."""

    def __init__(self, session, scope, checkpoint, observation):
        self.session, self.scope, self.observation = session, scope, observation
        self.transactions, self.connection = session.transactions, session._connection
        self.phase = self.transactions._storage_phase
        self.checkpoint, self.closed = checkpoint, False

    def finish(self):
        if (
            self.closed
            or self.scope is None
            or self.session.transactions is not self.transactions
            or self.session._connection is not self.connection
            or self.transactions._connection is not self.connection
            or type(self.phase) is not StorageObservationPhase
            or self.transactions._storage_phase is not self.phase
            or self.phase.session is not self.session
            or self.phase.scope is not self.scope
            or self.phase.observation.history != self.observation.history
        ):
            raise PermissionGrantReadError(_UNAVAILABLE)
        self.session.require_coherent_read()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)


def read_permissions(facts, phase):
    view = PermissionFacts(facts, _ReadLifetime(facts, phase))
    view.require_issued()
    return view


@contextmanager
def writer_permissions(facts, *, session, scope, checkpoint):
    require_writer_origin(facts, session=session, scope=scope, checkpoint=checkpoint)
    lifetime = _WriterLifetime(session, scope, checkpoint, facts.storage_observation)
    try:
        view = PermissionFacts(facts, lifetime)
        view.require_issued()
        yield view
        view.require_issued()
    finally:
        lifetime.closed = True
