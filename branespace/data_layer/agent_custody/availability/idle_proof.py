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
    frontier: tuple | None = None
    empty_conversation: tuple | None = None


class NoWorkProof:
    """A constant-size slot with identity-CAS publication, not a turn cache."""

    def __init__(self, *, _include_inputs=True):
        self._lock = Lock()
        self._slot = _Slot()
        # Independent queue prefix: a new turn must not retire an unchanged
        # input prefix. Both leases settle at the same native session exits.
        self._inputs = NoWorkProof(_include_inputs=False) if _include_inputs else None

    def lease(self, *, readonly):
        inputs = None if self._inputs is None else self._inputs.lease(readonly=readonly)
        with self._lock:
            return NoWorkLease(self, self._slot, readonly=readonly, inputs=inputs)

    def _matches(self, observed, witness):
        with self._lock:
            return self._slot is observed and observed.witness == witness

    def _invalidate(self, observed):
        with self._lock:
            if self._slot is not observed:
                return None
            self._slot = _Slot()
            return self._slot

    def _publish(self, observed, witness, frontier=None, empty_conversation=None):
        with self._lock:
            if self._slot is observed:
                self._slot = _Slot(witness, frontier, empty_conversation)


class NoWorkLease:
    """One native session's read proof, settled at two distinct lifetime exits."""

    def __init__(self, owner, observed, *, readonly, inputs=None):
        self._owner, self._observed, self._readonly = owner, observed, readonly
        self.inputs = inputs
        self._active_snapshot = False
        self._pending = self._settled = None
        self._pending_frontier = self._settled_frontier = None
        self._writer_frontier = None
        self._pending_conversation = self._settled_conversation = self._writer_conversation = None
        self._failed = False
        self._unstarted = None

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
        if self.inputs is not None:
            self.inputs.begin_snapshot()
        self._pending = self._settled = None
        self._pending_frontier = self._settled_frontier = None
        self._pending_conversation = self._settled_conversation = None
        self._active_snapshot = True

    def settle_snapshot(self):
        if self.inputs is not None:
            self.inputs.settle_snapshot()
        self._active_snapshot = False
        self._settled, self._pending = self._pending, None
        self._settled_frontier, self._pending_frontier = self._pending_frontier, None
        self._settled_conversation, self._pending_conversation = self._pending_conversation, None

    def conversation_is_empty(self, key):
        with self._owner._lock:
            return (
                not self._failed
                and self._observed is self._owner._slot
                and self._observed.empty_conversation == key
            )

    def stage_empty_conversation(self, key, *, pristine_scope):
        if self.can_stage:
            self._pending_conversation = key
        elif pristine_scope is not None and not self._readonly and not self._failed:
            self._writer_conversation = pristine_scope, key

    def frontier(self):
        # A newer session or a failed owner retires this observation. It cannot
        # be rebased onto the replacement slot.
        with self._owner._lock:
            return (
                self._observed.frontier
                if self._observed is not None
                and self._owner._slot is self._observed
                and not self._failed
                else None
            )

    def stage_frontier(self, value, *, transactions=None, scope=None):
        if self.can_stage:
            self._pending_frontier = value
        elif (
            scope is not None
            and transactions is not None
            and not self._readonly
            and not self._failed
            and transactions.pristine_writer(scope)
        ):
            # The audit saw only previously committed work. Later writes in this
            # transaction belong to the next delta. Publish after commit and clean close.
            self._writer_frontier = scope, value

    def stage(self, witness):
        if self.can_stage:
            self._pending = witness

    def unstarted(self, error, *, previous=None):
        """Remember only the native refusal, or its exact pre-entry translation."""
        if not self._readonly and not self._failed and self._unstarted is previous:
            self._unstarted = error

    def fail(self, error=None):
        if error is not None and error is self._unstarted:
            return
        if self.inputs is not None:
            self.inputs.fail()
        self._failed = True
        self._active_snapshot = False
        self._pending = self._settled = None
        self._pending_frontier = self._settled_frontier = None
        self._writer_frontier = None
        self._pending_conversation = self._settled_conversation = self._writer_conversation = None
        if self._observed is not None:
            self._owner._invalidate(self._observed)
            self._observed = None

    def finish_session(self, *, clean):
        if self.inputs is not None:
            self.inputs.finish_session(clean=clean)
        if not clean:
            self.fail()
        elif not self._failed and self._observed is not None:
            conversation = self._settled_conversation
            frontier = self._settled_frontier
            if self._writer_frontier is not None:
                scope, value = self._writer_frontier
                if getattr(scope, "outcome", getattr(scope, "_outcome", None)) == "committed":
                    frontier = value
            if self._writer_conversation is not None:
                scope, key = self._writer_conversation
                if getattr(scope, "_outcome", None) == "committed":
                    conversation = key
            global_selection = self._settled is not None or frontier is not None
            if global_selection or conversation is not None:
                self._owner._publish(
                    self._observed,
                    self._settled if global_selection else self._observed.witness,
                    frontier if global_selection else self._observed.frontier,
                    conversation or self._observed.empty_conversation,
                )
        self._pending = self._settled = None
        self._pending_frontier = self._settled_frontier = None
        self._writer_frontier = None
        self._pending_conversation = self._settled_conversation = self._writer_conversation = None
