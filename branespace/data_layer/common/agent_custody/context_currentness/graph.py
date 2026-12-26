"""Share a conversation's canonical facts inside its fixed Context read phase."""

from dataclasses import dataclass, replace
from importlib import import_module
from sys import modules as loaded_modules
from types import FunctionType

from branespace.data_layer.common.agent_custody.context_currentness.parts import (
    BRANE_FIELDS,
    EVENT_FIELDS,
    MAXIMUM_ROWS,
    MODEL_PRESET_FIELDS,
    context_graph_parts,
    model_preset_part,
)
from branespace.data_layer.common.agent_custody.currentness.invocation_graph import (
    InvocationGraphFacts,
    acquire_private_invocation,
)
from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
    decode_private_ownership,
)
from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.currentness.profiles import (
    decode_current_profiles,
    profile_query_parts,
)
from branespace.data_layer.common.agent_custody.turns.private_owner import require_turn_ownership
from branespace.data_layer.common.agent_custody.turns.records import (
    SELECTION_FIELDS,
    TURN_FIELDS,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import owned_storage_phase, require_observation
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.agents.sessions.personal_turns import (
    require_local_scope,
    require_profiles,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.kernel.ports.models.currentness import (
    ConversationContextFacts,
    ConversationContextSelector,
    RoutingContextSelector,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, slots=True)
class ContextGraphFacts:
    ownership: object
    conversation: object
    creation: object
    turn: object
    function_turn: object
    profile: object = NotImplemented

    routing: object = None

    def owner_facts(self):
        return (
            self.routing
            if self.routing is not None
            else ConversationContextFacts(self.turn, self.profile, self.function_turn)
        )


class ContextGraphAdapter:
    """Original native readers, sharing raw facts without retaining authority.

    Only callback-free acquisition in an admitted initial history takes this path. Custom
    readers, restored histories and attachments keep their ordinary dispatch.
    The enclosing read or writer owns the native entry and exit checkpoints.
    """

    def __init__(
        self, dialect, *classes, relation_class=None, profile_class=None, model_preset_class=None
    ):
        from branespace.data_layer.common.agent_custody.turns import (
            personal_operations,
            run_binding,
            store_operations,
        )
        from branespace.data_layer.common.transactions.query_parts import (
            ownership as ownership_facts,
        )

        from .routing import RoutingContextReads

        self.dialect = dialect
        self.routing = RoutingContextReads(dialect)
        self.readers = graph_reader_implementations(*classes)
        self.source_readers = (
            ()
            if relation_class is None
            else graph_reader_implementations(classes[5], classes[6], relation_class)
        )
        # Native composition already loaded these classes; inspection loads no code.
        self.ownership = loaded_modules[classes[4].__module__]
        modules = {loaded_modules[cls.__module__] for cls in classes}
        modules.update((personal_operations, run_binding, store_operations, ownership_facts))
        root = f"branespace.data_layer.{dialect}."
        modules.add(import_module(root + "runtime.exclusions"))
        if dialect == "sqlite":
            modules.add(import_module(root + "agents.conversation_turns.cohorts"))
        elif dialect != "postgresql":
            modules.add(import_module(root + "agents.conversations.personal_queries"))
        self.functions = tuple(
            (module, name, value)
            for module in modules
            for name, value in vars(module).items()
            if type(value) is FunctionType
        )
        self.profile_readers = (
            () if profile_class is None else graph_reader_implementations(profile_class)
        )
        profile_modules = (
            ()
            if profile_class is None
            else (
                loaded_modules[profile_class.__module__],
                import_module(
                    root
                    + (
                        "agents.sequential_presets.current"
                        if dialect == "sqlite"
                        else "agents.profiles.reads"
                    )
                ),
                import_module("branespace.data_layer.common.agent_custody.currentness.profiles"),
            )
        )
        if profile_modules and dialect != "sqlite":
            profile_modules += (
                import_module("branespace.data_layer.common.sequential.preset_records"),
            )
        self.profile_native = profile_modules[1] if profile_modules else None
        self.profile_functions = ImplementationBindings(
            binding
            for module in profile_modules
            for binding in capture_command_implementations(vars(module))
        )
        self.model_readers = (
            () if model_preset_class is None else graph_reader_implementations(model_preset_class)
        )
        self.model_functions = (
            ()
            if model_preset_class is None
            else capture_command_implementations(
                vars(loaded_modules[model_preset_class.__module__])
            )
        )
        model = (
            None if model_preset_class is None else loaded_modules[model_preset_class.__module__]
        )
        self.model_decoder = (
            None
            if model is None
            else getattr(model, "_record_from_row" if dialect == "sqlite" else "_record")
        )

    def current_profile_program(self, session):
        """Reuse a composed profile row only under its original native reader."""
        return (
            bool(self.profile_readers)
            and session.agent_profile_presets._legacy_only is False
            and session.agent_profile_presets._transactions is session.transactions
            and native_readers_match(
                (session.agent_profile_presets,), self.profile_readers, session._connection
            )
            and command_implementations_current(
                self.profile_functions, participants=(session.agent_profile_presets,)
            )
        )

    def current_context_program(self, session, request):
        """Only the original conversation reader borrows its enclosing read cut."""
        owners = (
            session.personal_turns,
            session.turns,
            session.local_identity,
            session.history,
            session.ownership,
            session.branes,
            session.events,
            session.function_tool_turns,
        )
        common = (
            request.history.transition_event_id is None
            and native_readers_match(owners, self.readers, session._connection)
            and all(
                getattr(owner, "_transactions", session.transactions) is session.transactions
                for owner in owners
            )
            and all(
                getattr(session.personal_turns, name) is participant
                for name, participant in (
                    ("_turns", session.turns),
                    ("_identities", session.local_identity),
                    ("_ownership", session.ownership),
                    ("_history", session.history),
                )
            )
            and all(getattr(module, name) is function for module, name, function in self.functions)
            and command_implementations_current(_GRAPH_PROGRAM, participants=(self,))
        )
        if not common:
            return False
        if type(request.owner) is RoutingContextSelector:
            return self.routing.current(session)
        return (
            type(request.owner) is ConversationContextSelector
            and not request.owner.claimed.attachments
            and request.owner.claimed.command_origin != "remote.channel"
            and self.current_profile_program(session)
            and bool(self.model_readers)
            and native_readers_match((session.presets,), self.model_readers, session._connection)
            and getattr(session.presets, "_transactions", session.transactions)
            is session.transactions
            and command_implementations_current(
                self.model_functions, participants=(session.presets,)
            )
        )

    def acquire(self, session, request, *, identity, profile_fact=None):
        scope = session.transactions._scope
        phase = owned_storage_phase(session.transactions, scope)
        if phase is None and scope is not None:
            return NotImplemented
        if phase is None or phase.session is not session:
            raise TransactionScopeError("Context graph requires its admitted owner.")
        phase.require_scope(scope)
        owners = (
            session.personal_turns,
            session.turns,
            session.local_identity,
            session.history,
            session.ownership,
            session.branes,
            session.events,
            session.function_tool_turns,
        )
        history = session._expected_history
        if history is None:
            revision = session._expected_revision
            if type(revision) is not CoreStorageRevision:
                return NotImplemented
            # Optional pins still require this owner's original, unenrolled
            # admission. The request cannot attest its own history.
            require_observation(
                phase.observation,
                identity=revision.identity,
                revision=revision,
                history=None,
            )
            history = phase.observation.history
        if (
            identity is None
            or history != request.history
            or history.transition_event_id is not None
            or not native_readers_match(owners, self.readers, session._connection)
            or any(
                getattr(module, name) is not function for module, name, function in self.functions
            )
        ):
            return NotImplemented
        for participant in owners:
            if (
                getattr(participant, "_transactions", session.transactions)
                is not session.transactions
            ):
                raise TransactionScopeError(
                    "Context graph participant belongs to another native phase."
                )
        personal = session.personal_turns
        if any(
            getattr(personal, name) is not expected
            for name, expected in (
                ("_turns", session.turns),
                ("_identities", session.local_identity),
                ("_ownership", session.ownership),
                ("_history", session.history),
            )
        ):
            return NotImplemented
        self._require_personal_history(session, history)
        function_turn = None
        if type(request.owner) is ConversationContextSelector:
            claimed = request.owner.claimed
            if claimed.attachments:
                return NotImplemented
            require_profiles((claimed.execution_profile,))
            require_local_scope(identity, request.principal)
            if claimed.command_origin == "remote.channel":
                # Remote custody keeps the full original function-tool graph,
                # including challenge and relation validation. Share its rows
                # with the private join; never manufacture a Run selector.
                function_turn = session.function_tool_turns.by_id(claimed.turn_id)
                if function_turn is not None and (
                    function_turn.turn.attachments
                    or function_turn.turn.conversation_id != request.conversation_id
                ):
                    return NotImplemented
        parts, plan = self._projection_parts(session, request, function_turn, profile_fact)
        sql, parameters = statement(parts, dialect=self.dialect, maximum_rows=plan[0])
        records = _read(session._connection, sql, parameters, dialect=self.dialect, bound=plan[0])
        return self._decode_projection(
            session, request, identity, history, function_turn, profile_fact, plan, records
        )

    @staticmethod
    def _require_personal_history(session, history):
        personal_history = session.personal_turns._expected_history
        if (
            personal_history is not None
            and personal_history != history
            or personal_history is None
            and history.anchor_id is not None
            or history.history_id != history.identity.history_id
            or getattr(session.history, "_expected_store_id", history.identity.store_id)
            != history.identity.store_id
        ):
            raise TransactionScopeError("Context graph has another admitted history.")

    def disclosure_parts(self, session, request, *, current_phase=None):
        history = session._expected_history
        if history is None and current_phase is not None:
            if (
                current_phase
                is not owned_storage_phase(session.transactions, session.transactions._scope)
                or current_phase.session is not session
                or current_phase.observation.history.anchor_id is not None
            ):
                return NotImplemented
            history = current_phase.observation.history
        if not self.current_context_program(session, request) or history != request.history:
            return NotImplemented
        self._require_personal_history(session, request.history)
        if type(request.owner) is ConversationContextSelector:
            require_profiles((request.owner.claimed.execution_profile,))
        return self._projection_parts(session, request, None, None)

    def disclosure_graph(self, session, request, identity, plan, records):
        require_local_scope(identity, request.principal)
        if not self.current_context_program(session, request):
            raise TransactionScopeError("Context disclosure changed its native reader.")
        return self._decode_projection(
            session, request, identity, request.history, None, None, plan, records
        )

    def _projection_parts(self, session, request, function_turn, profile_fact):
        parts, flags = context_graph_parts(
            request,
            dialect=self.dialect,
            ownership_columns=self.ownership._FACT_COLUMNS,
            function_turn=function_turn,
        )
        maximum = MAXIMUM_ROWS
        preset_id, known = None, False
        profiles = self.current_context_program(session, request)
        route = None
        if profiles and type(request.owner) is RoutingContextSelector:
            additional, route = self.routing.parts(request.owner)
            return (*parts, *additional), (
                maximum + route[-1] + 1,
                flags,
                False,
                None,
                False,
                route,
            )
        if profiles:
            preset_id = validate_preset_id(request.owner.claimed.selection.preset_id)
            known = profile_fact is not None and profile_fact[0] == preset_id
            parts += (model_preset_part(preset_id, dialect=self.dialect),)
            maximum += 1
            if not known:
                parts += profile_query_parts(
                    (preset_id,),
                    dialect=self.dialect,
                    event_match=self.profile_native.PROFILE_EVENT_MATCH,
                )
                maximum += 36
        return parts, (maximum, flags, profiles, preset_id, known, route)

    def _decode_projection(
        self, session, request, identity, history, function_turn, profile_fact, plan, records
    ):
        maximum, flags, profiles, preset_id, known, route = plan
        if len(records) > maximum:
            raise TransactionScopeError("Context projection exceeds its original bound.")
        graph_rows = (
            tuple(
                row
                for row in records
                if row["record_role"] not in ("profile", "binding", "event", "ctx_model_preset")
            )
            if profiles
            else records
        )
        if route is not None:
            graph_rows = tuple(
                row
                for row in graph_rows
                if row["record_role"] != "ctx_route_attempt"
                and not row["record_role"].startswith("rp_")
            )
        if len(graph_rows) > MAXIMUM_ROWS:
            raise TransactionScopeError("Context graph exceeds its original bound.")
        graph = self._decode(session, graph_rows, flags, request, identity, history, function_turn)
        if graph is not NotImplemented and route is not None:
            return replace(graph, routing=self.routing.decode(session, request, route, records))
        if not profiles or graph is NotImplemented:
            return graph
        model = tuple(row for row in records if row["record_role"] == "ctx_model_preset")
        if len(model) > 1 or model and model[0]["record_key"] != preset_id:
            raise TransactionScopeError("Context model preset is ambiguous.")
        if model:
            profile = self.model_decoder(
                {key: model[0]["ctx_mp_" + key] for key in MODEL_PRESET_FIELDS}
            )
        elif known:
            profile = profile_fact[1]
        else:
            agent = tuple(
                row for row in records if row["record_role"] in ("profile", "binding", "event")
            )
            decoder = (
                self.profile_native.event_from_row
                if self.dialect == "sqlite"
                else self.profile_native._event
            )
            _, profile = next(
                decode_current_profiles(
                    session.agent_profile_presets, (preset_id,), agent, event_decoder=decoder
                )
            )
        return replace(graph, profile=profile)

    def _decode(self, session, records, flags, request, identity, history, function_turn):
        def rows(role):
            return tuple(row for row in records if row["record_role"] == role)

        witness = rows("ctx_witness")
        if len(witness) != 1 or any(
            type(witness[0][name]) is not int or witness[0][name] not in (0, 1) for name in flags
        ):
            raise TransactionScopeError("Context graph witness is malformed.")
        witness = witness[0]
        if witness["ctx_exclusions"]:
            raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
        if witness.get("ctx_attachments"):
            return NotImplemented
        ownership, owned_brane = decode_private_ownership(
            records,
            request.principal,
            reader=session.ownership,
            columns=self.ownership._FACT_COLUMNS,
            with_resource=True,
        )
        conversations = rows("ctx_conversation")
        if len(conversations) > 1:
            raise TransactionScopeError("Context conversation is ambiguous.")
        conversation = creation = turn = None
        if conversations:
            row = conversations[0]
            conversation = Brane(**{name: row["ctx_brane_" + name] for name in BRANE_FIELDS})
            if row["ctx_creation_id"] is not None:
                creation = self.ownership._event(
                    {name: row["ctx_creation_" + name] for name in EVENT_FIELDS}
                )
        if ownership is not None and owned_brane != conversation:
            raise TransactionScopeError(
                "Context conversation differs from its canonical ownership graph."
            )
        if type(request.owner) is ConversationContextSelector:
            if request.owner.claimed.command_origin == "remote.channel":
                if function_turn is not None:
                    private = acquire_private_invocation(
                        session,
                        InvocationGraphFacts(
                            (),
                            function_turn,
                            identity,
                            history,
                            ownership,
                            tuple(
                                row["iv_private_turn_id"] for row in rows("iv_private_candidate")
                            ),
                        ),
                        function_turn.turn,
                    )
                    if private is NotImplemented:
                        return NotImplemented
                    turn = private[0]
                    if turn != function_turn.turn:
                        raise TransactionScopeError(
                            "Context turn contradicts private canonical facts."
                        )
            else:
                turn = self._personal_turn(
                    rows("ctx_turn"),
                    rows("ctx_lifecycle"),
                    witness,
                    session,
                    request,
                    history,
                    ownership,
                )
        return ContextGraphFacts(ownership, conversation, creation, turn, function_turn)

    def _personal_turn(self, projected, lifecycle, witness, session, request, history, ownership):
        if not projected and not lifecycle:
            return None
        if len(projected) != 1 or not lifecycle:
            raise AgentSessionTurnValidationError(
                "Canonical personal turn projection is unavailable."
            )
        row = projected[0]
        record = AgentSessionTurnRecord(
            **{name: row["ctx_turn_" + name] for name in TURN_FIELDS},
            selection=AgentSessionTurnSelection(
                **{name: row["ctx_turn_" + name] for name in SELECTION_FIELDS}
            ),
            attachments=(),
            attachment_egress_confirmed=False,
        )
        events = tuple(
            self.ownership._event({name: row["ctx_event_" + name] for name in EVENT_FIELDS})
            for row in sorted(lifecycle, key=lambda row: row["record_position"])
        )
        managed = require_turn_facts(record, events)
        principal = (
            request.principal
            if managed is None
            else PrincipalScope(
                managed.principal_id,
                managed.private_space_id,
            )
        )
        require_turn_ownership(record, principal, ownership)
        cohort = "history_transition_id" if self.dialect == "sqlite" else "history_id"
        expected = history.transition_event_id if self.dialect == "sqlite" else history.history_id
        if (
            witness["ctx_transition"]
            or row["ctx_turn_" + cohort] != expected
            or managed is not None
            and (managed.store_id, managed.history_id)
            != (history.identity.store_id, history.history_id)
        ):
            raise AgentSessionTurnValidationError("Turn belongs to another store or history.")
        return session.personal_turns._require_selected(
            record, (request.owner.claimed.execution_profile,)
        )


_GRAPH_PROGRAM = capture_command_implementations(globals())
