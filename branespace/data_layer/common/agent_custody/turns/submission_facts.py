"""One fresh personal submission's exact writer facts and native dispatch pins."""

from dataclasses import dataclass
from importlib import import_module
from sys import modules
from types import FunctionType, ModuleType

from branespace.data_layer.common.transactions.observations import (
    detached,
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    poison_failed_fragment,
)
from branespace.kernel.ports.agents.personal_turns import (
    PersonalSubmissionFacts,
    PersonalSubmissionRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, init=False)
class SubmissionAdapter:
    """Import-time pins for one bundled native composition; no provider callback."""

    dialect: str
    session_type: type
    names: tuple
    readers: tuple
    session_readers: tuple
    personal_reads: object
    personal_read_state: tuple
    fixed_classes: tuple
    fixed_bindings: tuple
    functions: tuple

    def __init__(self, dialect, session_type, *, personal_reads, **participants):
        object.__setattr__(self, "dialect", dialect)
        object.__setattr__(self, "session_type", session_type)
        object.__setattr__(self, "names", tuple(participants))
        object.__setattr__(self, "readers", graph_reader_implementations(*participants.values()))
        object.__setattr__(self, "session_readers", graph_reader_implementations(session_type))
        from branespace.data_layer.common.agent_custody.graph_sets import write as graph_writes
        from branespace.data_layer.common.agent_custody.turns import submission
        from branespace.data_layer.common.agent_custody.turns import (
            submission as submission_fragments,
        )
        from branespace.data_layer.common.transactions import canonical_commands
        from branespace.data_layer.common.transactions.query_parts import (
            ownership as ownership_facts,
        )
        from branespace.kernel.services.branes import service as brane_service

        from . import personal_operations, store_operations
        from . import personal_reads as personal_read_module

        object.__setattr__(self, "personal_reads", personal_reads)
        object.__setattr__(self, "personal_read_state", tuple(vars(personal_reads).items()))
        object.__setattr__(
            self,
            "fixed_classes",
            graph_reader_implementations(
                submission_fragments.SubmissionWrites,
                canonical_commands.ObservedBraneCommands,
                brane_service.BraneRegistryService,
                graph_writes.RelationProjectionWriter,
                personal_read_module.PersonalTurnReadAdapter,
            ),
        )
        object.__setattr__(
            self,
            "fixed_bindings",
            tuple(
                (module, name, getattr(module, name))
                for module, name in (
                    (submission, "SubmissionWrites"),
                    (submission_fragments, "SubmissionWrites"),
                    (canonical_commands, "ObservedBraneCommands"),
                    (canonical_commands, "BraneRegistryService"),
                    (brane_service, "BraneRegistryService"),
                    (canonical_commands, "RelationProjectionWriter"),
                    (graph_writes, "RelationProjectionWriter"),
                    (personal_read_module, "PersonalTurnReadAdapter"),
                )
            ),
        )
        dependencies = {modules[cls.__module__] for cls in participants.values()}
        dependencies.update(
            value
            for module in tuple(dependencies)
            for value in vars(module).values()
            if type(value) is ModuleType
            and value.__name__.startswith(f"branespace.data_layer.{dialect}.")
        )
        dependencies.update(
            (graph_writes, brane_service, personal_operations, store_operations, ownership_facts)
        )
        if dialect != "sqlite":
            from branespace.data_layer.common.agent_custody.inputs import intake_operations

            dependencies.add(intake_operations)
        if dialect in ("mysql", "oracle", "sqlserver"):
            # Relation projection resolves this fixed native module dynamically.
            dependencies.add(import_module(f"branespace.data_layer.{dialect}.database.statements"))
        dependencies.update((submission, canonical_commands, personal_read_module))
        object.__setattr__(
            self,
            "functions",
            tuple(
                (module, name, value)
                for module in dependencies
                for name, value in vars(module).items()
                if type(value) is FunctionType
            ),
        )

    def matches(self, session):
        if type(session) is not self.session_type:
            return False
        owners = tuple(getattr(session, name) for name in self.names)
        personal = session.personal_turns
        if (
            any(
                getattr(personal, name, None) is not getattr(session, target)
                for name, target in (
                    ("_turns", "turns"),
                    ("_identities", "local_identity"),
                    ("_ownership", "ownership"),
                    ("_history", "history"),
                )
            )
            or personal._expected_history != session._expected_history
            or getattr(session.turns, "_history", session.history) is not session.history
            or getattr(session.turns, "_conversations", session.conversations)
            is not session.conversations
            or getattr(session.conversations, "_ownership", session.ownership)
            is not session.ownership
        ):
            return False
        if (
            session.personal_turns._read_adapter is not self.personal_reads
            or any(
                getattr(self.personal_reads, name, None) is not value
                for name, value in self.personal_read_state
            )
            or any(
                getattr(getattr(self.personal_reads, name), "__func__", None) is not method
                for name, method in self.fixed_classes[4][1]
                if type(method) is FunctionType
            )
        ):
            return False
        graph = session.brane_commands
        service = getattr(graph, "_service", None)
        graph_type, _ = self.fixed_classes[1]
        service_type, service_methods = self.fixed_classes[2]
        if (
            type(graph) is not graph_type
            or type(service) is not service_type
            or any(
                getattr(graph, name, None) is not getattr(session, target)
                for name, target in (
                    ("_branes", "branes"),
                    ("_relations", "relations"),
                    ("_events", "events"),
                    ("_transactions", "transactions"),
                )
            )
            or any(
                getattr(service, name, None) is not getattr(session, target)
                for name, target in (
                    ("_branes", "branes"),
                    ("_relations", "relations"),
                    ("_events", "events"),
                    ("_transactions", "transactions"),
                )
            )
            or any(
                getattr(getattr(service, name), "__func__", None) is not method
                for name, method in service_methods
                if type(method) is FunctionType
            )
        ):
            return False
        return (
            native_readers_match((session,), self.session_readers, session._connection)
            and native_readers_match(owners, self.readers, session._connection)
            and all(
                getattr(owner, "_transactions", session.transactions) is session.transactions
                for name, owner in zip(self.names, owners, strict=True)
                if name != "transactions"
            )
            and all(
                vars(cls).get(name) is method
                for cls, methods in self.fixed_classes
                for name, method in methods
            )
            and type(session.brane_commands) is self.fixed_classes[1][0]
            and all(
                getattr(getattr(session.brane_commands, name), "__func__", None) is method
                for name, method in self.fixed_classes[1][1]
                if type(method) is FunctionType
            )
            and all(getattr(module, name) is value for module, name, value in self.fixed_bindings)
            and all(getattr(module, name) is value for module, name, value in self.functions)
        )

    def bind(self, session):
        return _Writer(self, session) if self.matches(session) else None


@dataclass(frozen=True)
class _Writer:
    adapter: SubmissionAdapter
    session: object

    def prepare(self, request, *, scope):
        return prepare_personal_submission(self.session, request, scope=scope, adapter=self.adapter)

    def apply(self, command, *, scope):
        from .submission import apply_personal_submission

        return apply_personal_submission(self.session, command, scope=scope, adapter=self.adapter)


def require_phase(session, scope):
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or scope is None
        or phase.scope is not scope
        or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Personal submission requires its original admitted writer.")
    return phase


def prepare_personal_submission(session, request, *, scope, adapter):
    phase = require_phase(session, scope)
    with poison_failed_fragment(phase):
        if hasattr(phase, "_personal_submission_facts"):
            raise TransactionScopeError("Personal submission facts were already acquired.")
        if type(request) is not PersonalSubmissionRequest:
            raise ValueError("Personal submission request is invalid.")
        request.__post_init__()
        request = detached(request)
        request.__post_init__()
        if (
            not adapter.matches(session)
            or request.history != phase.observation.history
            or request.history.transition_event_id is not None
        ):
            phase.require_unchanged(scope, phase._initial)
            return NotImplemented
        phase.require_read_unchanged(scope, phase._initial)
        # Even expired target receipts keep the original reserve/replay path.
        # No DELETE, reservation or other write has occurred at this point.
        if (
            session.idempotency.get(
                scope=request.receipt_scope, idempotency_key=request.idempotency_key
            )
            is not None
        ):
            return NotImplemented
        conversation = session.conversations.get_private_session(
            request.conversation_id, request.principal
        )
        session.intake.require_direct_submission_available(
            request.conversation_id, request.idempotency_key, scope=scope
        )
        facts = PersonalSubmissionFacts(
            request,
            conversation,
            session.turns.active_for_conversation(request.conversation_id),
            session.agent_profile_presets.get(request.selection.preset_id),
        )
        session.require_participants(scope)
        if not adapter.matches(session):
            raise TransactionScopeError("Personal submission changed its fixed native readers.")
        phase.require_read_unchanged(scope, phase._initial)
        phase._personal_submission_facts = detached(facts)
        return facts
