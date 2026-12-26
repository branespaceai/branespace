"""Fresh invocation facts in one original admitted writer, with no callbacks."""

from dataclasses import dataclass
from importlib import import_module
from sys import modules as loaded_modules
from types import FunctionType

from branespace.data_layer.common.agent_custody.currentness.invocation_parts import (
    MAXIMUM_ROWS,
    invocation_parts,
)
from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
    decode_private_ownership,
)
from branespace.data_layer.common.agent_custody.currentness.parents import (
    _read,
    decode_parents,
    invocation_move_part,
    invocation_move_rows,
    observe_runtime_parents,
)
from branespace.data_layer.common.agent_custody.turns.graph import decode_turn_graph
from branespace.data_layer.common.agent_custody.turns.private_owner import require_turn_ownership
from branespace.data_layer.common.agent_custody.turns.records import SELECTION_FIELDS, TURN_FIELDS
from branespace.data_layer.common.transactions.observations import (
    detached,
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.personal_turns import (
    require_local_scope,
    require_profiles,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import FunctionToolInvocationCurrentnessRequest


@dataclass(frozen=True, slots=True)
class InvocationGraphFacts:
    parents: tuple
    turn: FunctionToolTurnRows
    identity: object
    history: object
    ownership: object
    private_candidates: tuple
    moves: tuple = ()
    move_prefix: object = None


def acquire_private_invocation(session, facts, request):
    """Join the original private inventory with this call's canonical graph.

    The adapter pins the personal and ownership readers before acquisition and
    uses their original inventory and pure ownership validator. No injected
    reader is bypassed, and no history proof crosses a callback boundary.
    """
    principal = PrincipalScope(facts.identity.principal_id, facts.identity.private_space_id)
    require_profiles((request.execution_profile,))
    require_local_scope(facts.identity, principal)
    ownership = facts.ownership
    if ownership is None:
        raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
    candidates = facts.private_candidates
    if len(candidates) > 1:
        raise TransactionScopeError("Selected Run has ambiguous private-turn facts.")
    if not candidates:
        return None, ownership
    turn = facts.turn.turn
    if candidates[0] != turn.turn_id:
        return NotImplemented
    managed = require_turn_facts(turn, facts.turn.lifecycle)
    owner = (
        principal
        if managed is None
        else PrincipalScope(managed.principal_id, managed.private_space_id)
    )
    require_turn_ownership(turn, owner, ownership)
    return detached(turn), ownership


class InvocationGraphAdapter:
    """Code-only adapter configuration, captured when native composition loads.

    An overridden reader always retains its ordinary dispatch and checks. No
    positive authority decision or payload survives this single acquisition.
    """

    def __init__(self, dialect, *classes):
        from branespace.data_layer.common.agent_custody.turns import (
            personal_operations,
            run_binding,
            store_operations,
        )
        from branespace.data_layer.common.sequential import challenge_records, challenge_transitions
        from branespace.data_layer.common.transactions.query_parts import identity as identity_facts
        from branespace.data_layer.common.transactions.query_parts import (
            ownership as ownership_facts,
        )

        self.dialect = dialect
        self.readers = graph_reader_implementations(*classes)
        root = f"branespace.data_layer.{dialect}."
        self.identity = import_module(
            root
            + (
                "substrate.identity.current"
                if dialect == "sqlite"
                else "governance.identity.current"
            )
        )
        self.challenges = (
            import_module("branespace.data_layer.sqlite.agents.challenges.records")
            if dialect == "sqlite"
            else challenge_records
        )
        modules = {loaded_modules[cls.__module__] for cls in classes}
        modules.update(
            (
                self.identity,
                identity_facts,
                self.challenges,
                challenge_records,
                challenge_transitions,
                personal_operations,
                run_binding,
                store_operations,
                ownership_facts,
            )
        )
        self.ownership = loaded_modules[classes[-1].__module__]
        modules.update(
            (
                import_module(root + "runtime.exclusions"),
                import_module("branespace.data_layer.common.agent_custody.turns.candidates"),
            )
        )
        if dialect not in ("sqlite", "postgresql"):
            modules.add(import_module(root + "agents.conversations.personal_queries"))
        self.functions = tuple(
            (module, name, value)
            for module in modules
            for name, value in vars(module).items()
            if type(value) is FunctionType
        )

    def acquire_currentness(self, session, request):
        """Share the complete Run graph with model and native-effect acquisition."""
        expected = request.expected_turn
        if expected.attachments:
            return NotImplemented
        selected = self.model_selectors(request)
        graph = self.acquire(session, selected, scope=None, parents_request=request)
        return self.model_graph(session, request, selected, graph)

    def model_selectors(self, request):
        expected = request.expected_turn
        return FunctionToolInvocationCurrentnessRequest(
            request.history,
            request.job_id,
            request.run_id,
            request.delegation_id,
            expected.turn_id,
            expected.conversation_id,
            expected.accepted_event_sequence,
            expected.execution_profile,
        )

    def model_graph(self, session, request, selected, graph):
        if graph is NotImplemented:
            return NotImplemented
        require_local_scope(graph.identity, request.expected_principal)
        private = acquire_private_invocation(session, graph, selected)
        if private is NotImplemented:
            return NotImplemented
        return graph, private[0], private[1]

    def fixed_readers(self, session):
        """Recognize the fixed native program before borrowing a visit check."""
        return (
            all(
                getattr(getattr(self, name), "__func__", None) is method
                for name, method in _GRAPH_METHODS
            )
            and native_readers_match(
                (
                    session.function_tool_turns,
                    session.turns,
                    session.local_identity,
                    session.sequential_challenges,
                    session.personal_turns,
                    session.history,
                    session.ownership,
                ),
                self.readers,
                session._connection,
            )
            and all(getattr(module, name) is function for module, name, function in self.functions)
        )

    def acquire(self, session, request, *, scope, parents_request=None):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            MAX_FACT_ROWS,
            invocation_pair_parts,
            separate_invocation_pair,
        )
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(session.transactions, scope)
        if parents_request is not None and any(
            getattr(parents_request, name) != getattr(request, name)
            for name in ("job_id", "run_id", "delegation_id")
        ):
            raise TransactionScopeError("Complete Run graph has different parent selectors.")
        if phase is None:
            if scope is None or scope is not session.transactions._scope:
                raise TransactionScopeError("Invocation graph requires its caller's active writer.")
        else:
            if phase.session is not session:
                raise TransactionScopeError("Invocation graph belongs to another admitted phase.")
            phase.require_scope(scope)
        selection = self.selection_parts(session, request, parents_request=parents_request)
        if selection is NotImplemented:
            return NotImplemented
        history, parts, maximum = selection
        pair, pair_components = invocation_pair_parts(
            session, request.memory_authority, dialect=self.dialect
        )

        from branespace.data_layer.common.agent_custody.model_start.inputs import claim_reads

        claim = claim_reads(session, scope) if scope is not None else None
        steering = () if claim is None else claim.select_steering(request)

        def acquire():
            from branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse import (
                invocation_resource_parts,
                separate_invocation_resource,
            )

            resource = (
                invocation_resource_parts(session, dialect=self.dialect)
                if phase is not None
                else None
            )
            extra, resource_bound = ((), 0) if resource is None else resource[1:]
            readback = getattr(getattr(phase, "observation", None), "tool_readback", None)
            select_moves = (
                parents_request is None
                and scope is not None
                and readback is not None
                and readback.selection.approval_id is not None
            )
            moves = (invocation_move_part(request, self.dialect),) if select_moves else ()
            checkpoint = phase.read_checkpoint(scope) if pair or extra or moves else None
            graph_parts = (*parts, *pair, *steering, *moves)
            graph_bound = (
                maximum
                + (MAX_FACT_ROWS if pair else 0)
                + (2 if steering else 0)
                + (65 if moves else 0)
            )
            bound = graph_bound + resource_bound
            sql, parameters = statement(
                (*graph_parts, *extra),
                dialect=self.dialect,
                maximum_rows=bound,
                independent_owners=bool(pair or steering or moves or extra),
            )
            records = _read(
                session._connection,
                sql,
                parameters,
                dialect=self.dialect,
                bound=bound + int(bool(extra)),
            )
            if extra and len(records) > bound:
                # A stale resource locator cannot truncate or reject the invocation's own graph.
                phase.require_read_unchanged(scope, checkpoint)
                sql, parameters = statement(
                    graph_parts,
                    dialect=self.dialect,
                    maximum_rows=graph_bound,
                    independent_owners=bool(pair or steering or moves),
                )
                records = _read(
                    session._connection, sql, parameters, dialect=self.dialect, bound=graph_bound
                )
            elif resource is not None:
                records = separate_invocation_resource(phase, resource, records, checkpoint)
            if steering:
                claim.require()
                claim.steering_rows = tuple(
                    (row["model_input_turn_id"], row["model_input_deleted"])
                    for row in records
                    if row["record_role"] == "model_steering"
                )
                records = [row for row in records if row["record_role"] != "model_steering"]
            if pair:
                records = separate_invocation_pair(
                    session,
                    request.memory_authority,
                    records,
                    checkpoint,
                    components=pair_components,
                )
            if moves:
                move_rows = invocation_move_rows(records)
                records = [row for row in records if row["record_role"] != "currentness_move"]
            if (pair or steering or extra or moves) and len(records) > maximum:
                raise TransactionScopeError("Invocation graph exceeds its bounded evidence.")
            facts = self._decode(records, request, history, session.ownership, parents_request)
            if facts is not NotImplemented:
                observe_runtime_parents(session, request, records)
                if moves:
                    phase.require_read_unchanged(scope, checkpoint)
                    phase._invocation_move_inputs = (
                        checkpoint,
                        request,
                        facts.parents[:2],
                        move_rows,
                    )
            return facts

        if phase is None or scope is not None or pair:
            return acquire()
        from branespace.data_layer.common.transactions.phase import read_observed_record

        # These are canonical native facts, never an invocation admission. Each
        # caller still checks its request and its own fresh boundary. An owned
        # callback mutation retires the phase's observation segment. Writers
        # always acquire fresh facts here. Their bounded invocation-parent owner
        # already owns any exact callback-interval handoff; layering a second
        # writer memo adds native checks and cannot prove foreign-write absence
        # on READ COMMITTED engines.
        # Replaced native readers took the ordinary path above on every access.
        return read_observed_record(
            session.function_tool_turns,
            participant="function_tool_turns",
            key=(
                "invocation_graph",
                self.dialect,
                request.history,
                request.job_id,
                request.run_id,
                request.delegation_id,
                request.turn_id,
                request.conversation_id,
                request.accepted_event_sequence,
                request.execution_profile,
                None if parents_request is None else parents_request.prefix_read_limit,
            ),
            read=acquire,
        )

    def selection_parts(self, session, request, *, parents_request=None):
        """Build the native graph only for the selected participants and their pinned history."""
        owners = (
            session.function_tool_turns,
            session.turns,
            session.local_identity,
            session.sequential_challenges,
            session.personal_turns,
            session.history,
            session.ownership,
        )
        history = session._expected_history
        if (
            history is None
            or history.transition_event_id is not None
            or not self.fixed_readers(session)
        ):
            return NotImplemented
        personal, function = session.personal_turns, session.function_tool_turns
        for participant in owners:
            if (
                participant._connection is not session._connection
                or getattr(participant, "_transactions", session.transactions)
                is not session.transactions
            ):
                raise TransactionScopeError(
                    "Invocation graph participant belongs to another native phase."
                )
        for name, expected in (
            ("_turns", session.turns),
            ("_identities", session.local_identity),
            ("_ownership", session.ownership),
            ("_history", session.history),
        ):
            if getattr(personal, name) is not expected:
                return NotImplemented
        if self.dialect != "sqlite":
            if (
                function._turns is not session.turns
                or function._challenges is not session.sequential_challenges
            ):
                return NotImplemented
            if (
                session.turns._history is not session.history
                or session.turns._expected_history != history
            ):
                return NotImplemented
            for participant in (
                function._turns,
                function._events,
                function._branes,
                function._relations,
                function._challenges,
            ):
                if (
                    participant._connection is not session._connection
                    or participant._transactions is not session.transactions
                ):
                    raise TransactionScopeError(
                        "Function-tool turn participant belongs to another session."
                    )
        # read_invocation_currentness admits this exact phase and brackets the
        # callback-free acquisition with its original native checkpoint. It
        # rechecks participants and admission before releasing detached facts.
        # Native read custody belongs to that operation, including SQL Server.
        if (
            personal._expected_history != history
            or history.history_id != history.identity.history_id
            or getattr(session.history, "_expected_store_id", history.identity.store_id)
            != history.identity.store_id
        ):
            raise TransactionScopeError("Invocation graph has another admitted history.")
        parts = invocation_parts(
            request,
            dialect=self.dialect,
            identity_parts=self.identity.current_identity_query_parts,
            challenge_fields=self.challenges.CHALLENGE_COLUMNS,
            ownership_columns=self.ownership._FACT_COLUMNS,
            parents_request=parents_request,
        )
        maximum = MAXIMUM_ROWS + (
            0 if parents_request is None else parents_request.prefix_read_limit + 1
        )
        return history, parts, maximum

    def _decode(self, records, request, history, ownership_reader, parents_request=None):
        def rows(role):
            return tuple(row for row in records if row["record_role"] == role)

        witness = rows("iv_witness")
        if len(witness) != 1 or any(
            type(witness[0][name]) is not int or witness[0][name] not in (0, 1)
            for name in ("iv_attachments", "iv_transition", "iv_exclusions")
        ):
            raise TransactionScopeError("Invocation graph witness is malformed.")
        if witness[0]["iv_attachments"]:
            return NotImplemented
        if witness[0]["iv_exclusions"]:
            raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
        identities = {row["iv_run_turn_id"] for row in rows("iv_run")}
        if len(identities) > 1:
            raise ValueError("function_tool_turn_join_not_unique")
        if not identities:
            return NotImplemented
        if validate_uuid("turn_id", identities.pop()) != request.turn_id:
            raise TransactionScopeError("Invocation turn changed its exact selector.")
        projected = rows("iv_projection")
        if len(projected) != 1:
            raise ValueError("function_tool_turn_history_invalid")
        row = projected[0]
        turn = AgentSessionTurnRecord(
            **{name: row["iv_turn_" + name] for name in TURN_FIELDS},
            selection=AgentSessionTurnSelection(
                **{name: row["iv_turn_" + name] for name in SELECTION_FIELDS}
            ),
            attachments=(),
            attachment_egress_confirmed=False,
        )
        if (
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        ) != (
            request.turn_id,
            request.conversation_id,
            request.accepted_event_sequence,
            request.execution_profile,
        ):
            raise TransactionScopeError("Invocation turn changed its exact selector.")
        graph = decode_turn_graph(records, dialect=self.dialect)
        if not 1 <= len(graph.lifecycle) <= 5 or graph.brane is None:
            raise ValueError("function_tool_turn_history_invalid")
        managed = require_turn_facts(turn, graph.lifecycle)
        # Complete canonical lifecycle rows already prove both history endpoints
        # exist. The joined witness retains the intervening-transition check.
        cohort = "history_transition_id" if self.dialect == "sqlite" else "history_id"
        expected_cohort = (
            history.transition_event_id if self.dialect == "sqlite" else history.history_id
        )
        if (
            witness[0]["iv_transition"]
            or row["iv_turn_" + cohort] != expected_cohort
            or managed is not None
            and (managed.store_id, managed.history_id)
            != (history.identity.store_id, history.history_id)
        ):
            raise AgentSessionTurnValidationError("Turn belongs to another store or history.")
        bound = tuple(
            event
            for event in graph.lifecycle
            if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
        )
        if len(bound) > 1:
            raise ValueError("function_tool_turn_binding_not_unique")
        challenge = None
        values = rows("iv_challenge")
        if bound:
            selector = validate_uuid(
                "initial_challenge_id", bound[0].payload["initial_challenge_id"]
            )
            if len(values) > 1 or values and values[0]["record_key"] != selector:
                raise SequentialRunChallengePersistenceError("Initial Run challenge is ambiguous.")
            if values:
                challenge = self.challenges._challenge_from_row_or_none(
                    {
                        name: values[0]["iv_challenge_" + name]
                        for name in self.challenges.CHALLENGE_COLUMNS
                    }
                )
                if challenge is None:
                    raise SequentialRunChallengePersistenceError(
                        "Durable initial Run challenge is invalid."
                    )
        elif values:
            raise SequentialRunChallengePersistenceError("Initial Run challenge has no binding.")
        identity = self.identity.decode_current_identity_records(
            tuple(row for row in records if row["record_role"].startswith("identity_"))
        )
        if identity is None:
            return NotImplemented
        parents = decode_parents(
            tuple(row for row in records if row["record_role"].startswith("currentness_")),
            request if parents_request is None else parents_request,
            dialect=self.dialect,
            include_moves=parents_request is not None,
        )
        return InvocationGraphFacts(
            parents[:3],
            FunctionToolTurnRows(
                turn,
                graph.brane,
                graph.brane_event,
                graph.lifecycle,
                graph.relations,
                graph.relation_events,
                challenge,
            ),
            identity,
            history,
            decode_private_ownership(
                records,
                PrincipalScope(identity.principal_id, identity.private_space_id),
                reader=ownership_reader,
                columns=self.ownership._FACT_COLUMNS,
            ),
            tuple(row["iv_private_turn_id"] for row in rows("iv_private_candidate")),
            parents[3],
            parents[4],
        )


_GRAPH_METHODS = tuple(
    (name, method)
    for name, method in vars(InvocationGraphAdapter).items()
    if type(method) is FunctionType
)
