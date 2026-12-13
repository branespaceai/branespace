"""Private same-writer inputs for the original local model-claim program."""

from inspect import getattr_static
from types import FunctionType

from branespace.data_layer.common.agent_custody.model_start.rowsets import ModelStartRows
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _programs(cls):
    return tuple(
        (name, value)
        for base in reversed(cls.__mro__)
        for name, value in vars(base).items()
        if type(value) in (FunctionType, staticmethod, classmethod, property)
    )


def _original(owner, cls, programs):
    if (
        type(owner) is not cls
        or cls.__getattribute__ is not object.__getattribute__
        or getattr_static(cls, "__getattr__", None) is not None
    ):
        return False
    return all(
        name not in vars(owner) and getattr_static(owner, name, None) is value
        for name, value in programs
    )


class ModelClaimInputAdapter:
    """Immutable code pins; the concrete adapter explicitly selects support."""

    def __init__(self, session_type, graph, *classes):
        self.session_type, self.graph = session_type, graph
        # Dispatch sees the override. A super() call can still use the base method.
        self.session_programs = tuple(dict(_programs(session_type)).items())
        self.session_definitions = capture_command_implementations({"session": session_type})
        self.programs = tuple((cls, _programs(cls)) for cls in classes)
        self.model_start_rows = ModelStartRows(graph.dialect)

    def eligible(self, session):
        if not _original(session, self.session_type, self.session_programs):
            return False
        if not self.session_definitions.current():
            return False
        owners = (session.personal_inputs, session.runtime, session.sequential_delegations)
        if any(
            not _original(owner, cls, programs)
            for owner, (cls, programs) in zip(owners, self.programs, strict=True)
        ):
            return False
        graph_owners = (
            session.function_tool_turns,
            session.turns,
            session.local_identity,
            session.sequential_challenges,
            session.personal_turns,
            session.history,
            session.ownership,
        )
        return not (
            any(
                not _original(owner, cls, methods)
                for owner, (cls, methods) in zip(graph_owners, self.graph.readers, strict=True)
            )
            or any(
                getattr_static(module, name, None) is not value
                for module, name, value in self.graph.functions
            )
            or session._expected_history is None
            or session._expected_history.transition_event_id is not None
        )

    def select(self, session, scope):
        return _ClaimReads(session, scope, self) if self.eligible(session) else None


class _ClaimReads:
    def __init__(self, session, scope, adapter):
        self.session, self.scope, self.adapter = session, scope, adapter
        self.transactions, self.phase = session.transactions, session.transactions._storage_phase
        self.closed, self.request, self.facts = False, None, None
        self.steering_rows = ()
        if type(self.phase) is not StorageObservationPhase:
            raise TransactionScopeError("Model inputs require their original storage visit.")
        self.checkpoint = self.phase.read_checkpoint(scope)
        self.require()

    def require(self):
        if (
            self.closed
            or type(self.phase) is not StorageObservationPhase
            or self.scope is None
            or self.phase.session is not self.session
            or self.phase.scope is not self.scope
            or self.session.transactions is not self.transactions
            or self.transactions._storage_phase is not self.phase
        ):
            raise TransactionScopeError("Model inputs lost their original writer.")
        if not self.adapter.eligible(self.session):
            raise TransactionScopeError("Model input dispatch changed in its writer.")
        self.session.require_participants(self.scope)
        self.phase.require_read_unchanged(self.scope, self.checkpoint)

    def bind(self, request):
        self.require()
        if (
            self.request is not None
            or getattr(self.phase, "_model_claim_input_reads", None) is not None
        ):
            raise TransactionScopeError("Model inputs cannot be rebound.")
        self.request = request
        self.phase._model_claim_input_reads = self

    def remember(self, facts):
        self.require()
        if facts.request != self.request or facts.history != self.phase.observation.history:
            raise TransactionScopeError("Model inputs changed their complete parent selectors.")
        if self.facts is not None and self.facts != facts:
            raise TransactionScopeError("Model inputs changed before their first write.")
        self.facts = detached(facts)

    def parents(self, job_id, run_id, delegation_id):
        self.require()
        if self.facts is None or (job_id, run_id, delegation_id) != (
            self.request.job_id,
            self.request.run_id,
            self.request.delegation_id,
        ):
            raise TransactionScopeError("Model start has no complete owned parent facts.")
        return detached((self.facts.job, self.facts.run, self.facts.delegation))

    def model_start_rows(self):
        self.require()
        rows = self.adapter.model_start_rows
        return rows if rows.eligible(self.session) else None

    def select_steering(self, request):
        if request != self.request or not fixed_writer_reads_excluded(self.session):
            return ()
        from .steering import steering_part

        return (steering_part(request, self.adapter.graph.dialect),)

    def steering(self):
        self.require()
        if self.facts is None or self.facts.identity is None:
            raise TransactionScopeError("Model steering has no owned private identity.")
        identity = self.facts.identity
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        store = self.session.personal_inputs.bound(principal, self.scope)
        # The original queue validates the full Run-to-turn union, deletion,
        # ownership and every pending input. Only its local admission interval
        # spans these sibling calls, in the same unchanged serialized writer.
        if store._operation_admission is not None:
            raise TransactionScopeError("Model steering input operation is already active.")
        store._operation_admission = (self.phase.observation.history, set(), {})
        try:
            turn = self.facts.private_turn
            if (
                turn is not None
                and self.facts.turn is not None
                and turn == self.facts.turn.turn
                and turn.run_id == self.request.run_id
                and self.facts.conversation_ownership is not None
                and self.steering_rows == ((turn.turn_id, 0),)
                and fixed_writer_reads_excluded(self.session)
                and store._input_reads.eligible(store)
                and store._personal_turns is self.session.personal_turns
                and store._ownership is self.session.ownership
                and store._deletions is self.session.deletions
            ):
                from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
                    read_personal_list,
                )

                # The graph validated the current private turn and its owner. The
                # same statement selected every historical Run correlation and
                # proved the absence of a tombstone. Validate the complete queue.
                store._operation_admission[1].add(turn.conversation_id)
                store._operation_admission[2][turn.conversation_id, principal] = False
                records = read_personal_list(
                    store,
                    turn.conversation_id,
                    active=True,
                    adapter=store._input_reads,
                    known_turns={turn.turn_id: turn},
                )
            else:
                turn = store.turn_for_run(self.request.run_id)
                records = () if turn is None else store.list(turn.conversation_id)
            result = turn is not None and any(
                item.mode == "steer"
                and item.target_turn_id == turn.turn_id
                and item.state in {"pending", "applied"}
                for item in records
            )
            self.require()
            return result
        finally:
            store._operation_admission = None

    def close(self):
        if not self.closed:
            self.closed, self.facts = True, None
            if getattr(self.phase, "_model_claim_input_reads", None) is self:
                self.phase._model_claim_input_reads = None


def claim_reads(session, scope):
    phase = session.transactions._storage_phase
    owner = getattr(phase, "_model_claim_input_reads", None)
    if owner is None:
        return None
    if type(owner) is not _ClaimReads or owner.session is not session or owner.scope is not scope:
        raise TransactionScopeError("Model inputs belong to another writer.")
    owner.require()
    return owner


def remember_claim_parents(session, scope, facts):
    owner = claim_reads(session, scope)
    if owner is not None:
        owner.remember(facts)
