"""Fixed prompt read loans within a canonical writer."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class FixedPromptObservation:
    """Private loan from an admitted writer to its exact captured command.

    The protected SQLite/Oracle interval excludes other writers. Only explicit
    callback-free fragments can advance the native frontier; between fragments
    it must remain unchanged. No authority result or native witness leaves this
    command, and unclassified commands never acquire this loan.
    """

    def __init__(self, admitted, fixed, *, domains, program):
        from importlib import import_module

        from branespace.data_layer.common.transactions import observations
        from branespace.data_layer.common.transactions.observations import (
            TransactionObservations,
            _PromptWriteInterval,
        )

        self.phase, self.admitted, self.program = fixed, admitted, program
        self._program = program
        self.transactions = fixed.session.transactions
        self.interval = getattr(self.transactions, "_prompt_write_interval", None)
        self.proofs, self.active, self.writing = {}, False, False
        self.records = TransactionObservations(self._read_witness)
        if (
            not domains
            or getattr(fixed.session, "_prompt_observations", None) is None
            or type(self.interval) is not _PromptWriteInterval
            or self.interval.dialect not in ("sqlite", "oracle")
            or self.interval.session is not fixed.session
            or self.interval.scope is not fixed.scope
            or self.interval.depth
            or self.transactions._storage_phase is not admitted
            or not program()
        ):
            return
        admitted.require_scope(fixed.scope)
        batch = getattr(fixed.session, "_observe_prompt_read_set", None)
        path = (
            "sqlite.agents.conversation_turns.composition"
            if self.interval.dialect == "sqlite"
            else "oracle.agents.composition.session"
        )
        native = import_module("branespace.data_layer." + path)
        original_batch = getattr(native, "_PROMPT_READ_SET_OBSERVER", None)
        original = (
            original_batch is not None
            and getattr(batch, "__self__", None) is fixed.session
            and getattr(batch, "__func__", None) is original_batch
            and observations.observe_prompt_read_set is observations._PROMPT_READ_SET_IMPLEMENTATION
        )
        acquired = (
            batch(domains)
            if original
            else {
                domain: fixed.session.observe_prompt_reads(dependency=domain) for domain in domains
            }
        )
        self.proofs = {domain: proof for domain, proof in acquired.items() if proof is not None}
        if not self.proofs:
            return
        self.generation = next(iter(self.proofs.values())).local_owner.prompt_generation
        self.frontier = self.interval._witness()

    @contextmanager
    def activate(self):
        if not self.proofs:
            yield
            return
        self.active = True
        self.phase._prompt_observation_loan = self
        try:
            yield
        finally:
            if not self.program():
                self._retire()
            self.active = False
            self.proofs.clear()
            self.records.clear()
            self.phase._prompt_observation_loan = None

    def _retire(self):
        # Losing this command's eligibility also ends preservation for OTHER
        # prompt keys at commit, not merely the entries borrowed by this loan.
        self.interval.safe = False
        self.proofs.clear()
        self.records.clear()

    def _eligible(self, dependency):
        phase, interval = self.phase, self.interval
        if dependency not in self.proofs:
            return False
        if not self.active or self.writing or interval.depth != 1:
            self.records.clear()
            return False
        if (
            self.transactions._storage_phase is not phase
            or getattr(phase, "_prompt_observation_loan", None) is not self
            or not interval.safe
            or dependency not in interval.preserved
            or not self.program()
            or getattr(getattr(phase, "_exit_owner", None), "_suspended", False)
        ):
            self._retire()
            return False
        phase.require_scope(phase.scope)
        # Session context and custody are sampled at native boundaries; this
        # local eligibility still rejects a retired physical profile.
        if interval.dialect == "oracle" and not self.transactions._writer_change_tracking():
            self._retire()
            return False
        if not self._fixed_native_segment() and interval._witness() != self.frontier:
            self._retire()
            raise TransactionScopeError("Fixed command changed outside its owned fragment.")
        proof = self.proofs.get(dependency)
        return proof is not None and proof.local_owner.prompt_generation == self.generation

    def _fixed_native_segment(self):
        """Only the captured invocation program can omit internal native probes."""
        from branespace.data_layer.common.transactions.observations import (
            _PROMPT_INTERVAL_HANDOFF_METHODS,
            _PromptWriteInterval,
        )
        from branespace.data_layer.common.transactions.phase import (
            _ClosedCommandPhase,
            closed_writer_lifetime_active,
        )

        phase, interval = self.phase, self.interval
        if (
            interval.dialect != "oracle"
            or type(interval) is not _PromptWriteInterval
            or self.program is not self._program
            or type(phase) is not _ClosedCommandPhase
            or getattr(phase, "_invocation_observations", None) is not self
            or getattr(phase, "_invocation_store", None) is None
            or any(
                getattr(getattr(interval, name), "__self__", None) is not interval
                or getattr(getattr(interval, name), "__func__", None) is not original
                for name, original in _PROMPT_INTERVAL_HANDOFF_METHODS
            )
        ):
            return False
        return closed_writer_lifetime_active(self.transactions, phase.scope)

    def proof(self, dependency):
        return self.proofs.get(dependency) if self._eligible(dependency) else None

    def _read_witness(self):
        return self.frontier if self._eligible("authorization") else None

    @contextmanager
    def owned_fragment(self):
        # Only the captured command calls this around its known writes. The
        # command's eligibility is checked before and after, never inherited by
        # a public callback or a nested replacement program.
        eligible = self._eligible("authorization") if self.proofs else False
        self.writing = True
        self.records.clear()
        try:
            yield
        except BaseException:
            if self.interval is not None:
                self.interval.safe = False
            raise
        finally:
            self.writing = False
        current = self.program()
        if not current and self.interval is not None:
            self._retire()
        elif eligible and self.interval.safe:
            self.frontier = self.interval._witness()
        else:
            self.proofs.clear()


def eligible_fixed_observation(transactions, *, dependency="authorization"):
    """Return only the exact enrolled command with a live unchanged proof."""
    phase = getattr(transactions, "_storage_phase", None)
    loan = getattr(phase, "_prompt_observation_loan", None)
    return (
        phase
        if type(loan) is FixedPromptObservation and loan.proof(dependency) is not None
        else None
    )


def read_prompt_authorization(session, observations, key, read, **retention):
    """On a closed writer, a miss belongs to its original adapter reader."""
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

    phase = getattr(getattr(session, "transactions", None), "_storage_phase", None)
    if type(phase) is _ClosedCommandPhase:
        value = observations.retained_in_session(session, key, dependency="authorization")
        return read() if value is NotImplemented else value
    # The fixed authorization readers acquire provenance and ceremony facts.
    # Credential release and permission checks use their own current authority.
    return observations.read_in_session(
        session,
        key,
        read,
        dependency="authorization",
        allow_snapshot_result=True,
        **retention,
    )


def read_phase_authority(transactions, connection, key, read):
    """Read raw boundary rows once per unchanged native phase, never a verdict."""
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        records = phase_record_observations(phase)
        if records is None:
            return read()
    elif eligible_fixed_observation(transactions) is not None:
        records = phase._prompt_observation_loan.records
    else:
        return read()
    if (
        phase.session.transactions is not transactions
        or phase.session._connection is not connection
        or transactions._connection is not connection
    ):
        raise TransactionScopeError("Current rows belong to another native owner.")
    phase.require_scope(phase.scope)
    return records.read(("direct_authority_rows", key), read)
