"""One provider-retained, settled negative selection proof; never authority."""

from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True, slots=True)
class NoWorkWitness:
    history_digest: str
    scope_digest: str
    head_id: str | None
    head_sequence: int
    candidate_digest: str
    candidate_count: int


@dataclass(frozen=True, slots=True)
class _Slot:
    witness: NoWorkWitness | None = None


class NoWorkProof:
    """A constant-size slot with identity-CAS publication, not a turn cache."""

    def __init__(self):
        self._lock = Lock()
        self._slot = _Slot()

    def lease(self, *, readonly):
        with self._lock:
            return NoWorkLease(self, self._slot, readonly=readonly)

    def _matches(self, observed, witness):
        with self._lock:
            return self._slot is observed and observed.witness == witness

    def _invalidate(self, observed):
        with self._lock:
            if self._slot is not observed:
                return None
            self._slot = _Slot()
            return self._slot

    def _publish(self, observed, witness):
        with self._lock:
            if self._slot is observed:
                self._slot = _Slot(witness)


class NoWorkLease:
    """One native session's read proof, settled at two distinct lifetime exits."""

    def __init__(self, owner, observed, *, readonly):
        self._owner, self._observed, self._readonly = owner, observed, readonly
        self._active_snapshot = False
        self._pending = self._settled = None
        self._failed = False

    def eligible(self, scope):
        # The native caller has already checked the exact serialized writer
        # scope, or the session explicitly owns a coherent read snapshot.
        return not self._failed and (self._active_snapshot or scope is not None)

    @property
    def has_witness(self):
        return self._observed is not None and self._observed.witness is not None

    @property
    def can_stage(self):
        return self._readonly and self._active_snapshot and not self._failed

    def matches(self, witness):
        if self._observed is None:
            return False
        previous = self._observed.witness
        if (
            previous is not None
            and previous.history_digest == witness.history_digest
            and (
                witness.head_sequence < previous.head_sequence
                or (
                    witness.head_sequence == previous.head_sequence
                    and witness.head_id != previous.head_id
                )
            )
        ):
            self.fail()
            return False
        if self._owner._matches(self._observed, witness):
            return True
        self._observed = self._owner._invalidate(self._observed)
        return False

    def begin_snapshot(self):
        self._pending = self._settled = None
        self._active_snapshot = True

    def settle_snapshot(self):
        self._active_snapshot = False
        self._settled, self._pending = self._pending, None

    def stage(self, witness):
        if self.can_stage:
            self._pending = witness

    def fail(self):
        self._failed = True
        self._active_snapshot = False
        self._pending = self._settled = None
        if self._observed is not None:
            self._owner._invalidate(self._observed)
            self._observed = None

    def finish_session(self, *, clean):
        if not clean:
            self.fail()
        elif self._readonly and not self._failed and self._settled is not None:
            self._owner._publish(self._observed, self._settled)
        self._pending = self._settled = None
