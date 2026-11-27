"""History and private ownership in the selected context graph snapshot."""

from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.identity import PrincipalScope
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class ContextHistoryReadContract:
    def test_context_graph_matches_original_readers_in_one_statement(self):
        from branespace.data_layer.common.agent_custody.context_currentness.read import _owner_facts

        owner, request = self.context_request()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            owner.storage_provider.phase_session(
                readonly=True, expected_history=request.history
            ) as phase,
            phase.admitted_read() as (session, _),
        ):
            adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
            identity = session.local_identity.read()
            expected = session.ownership.get_owned(request.conversation_id, request.principal)
            brane = session.branes.get_brane(request.conversation_id)
            creation = session.events.get_event(brane.source_event_id)
            original = _owner_facts(session, request)
            with meter.enabled(), meter.measure("context_graph"):
                graph = adapter.acquire(session, request, identity=identity)
            self.assertIsNot(graph, NotImplemented)
            self.assertEqual(
                (graph.ownership, graph.conversation, graph.creation), (expected, brane, creation)
            )
            self.assertEqual(
                (graph.turn, graph.function_turn), (original.turn, original.function_turn)
            )
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["context_graph"]["product"]["execute"], 1)
        from tests.integration.models.context.test_preparation import (
            fixed_join_checks_substituted_readers_and_keeps_outer_boundary,
        )

        fixed_join_checks_substituted_readers_and_keeps_outer_boundary(self)

    def _optional_context_history_provider(self, owner):
        provider = getattr(owner.storage_provider, "native", owner.storage_provider)
        if self.dialect == "sqlserver":
            from branespace.data_layer.sqlserver.transactions.ownership import (
                SQLServerRuntimeConnections,
            )

            connections = SQLServerRuntimeConnections(
                provider.destination,
                retain=False,
                expected_revision=provider.expected_revision,
            )
            self.addCleanup(connections.close)
            provider = replace(provider, connections=connections)
        else:
            slot = "resources" if self.dialect == "mysql" else "connection_owner"
            provider = replace(provider, **{slot: None})
        return replace(provider, expected_history=None)

    def test_context_graph_uses_optional_pin_writers_own_admitted_history(self):
        from branespace.data_layer.common.agent_custody.context_currentness.read import _owner_facts

        owner, request = self.context_request()
        provider = self._optional_context_history_provider(owner)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            provider.phase_session() as native,
            native.admitted_readback_transaction() as (session, _, history),
        ):
            self.assertIsNone(session._expected_history)
            self.assertIsNone(session.personal_turns._expected_history)
            self.assertEqual(history, request.history)
            phase = session.transactions._storage_phase
            admission, initial = phase.observation, phase._initial
            adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
            identity = session.local_identity.read()
            expected = _owner_facts(session, request)
            ownership = session.ownership.get_owned(request.conversation_id, request.principal)
            conversation = session.branes.get_brane(request.conversation_id)
            creation = session.events.get_event(conversation.source_event_id)
            with meter.enabled(), meter.measure("optional_context_graph"):
                graph = adapter.acquire(session, request, identity=identity)
            self.assertIsNot(graph, NotImplemented)
            self.assertEqual(
                (graph.ownership, graph.conversation, graph.creation),
                (ownership, conversation, creation),
            )
            self.assertEqual(
                (graph.turn, graph.function_turn), (expected.turn, expected.function_turn)
            )
            self.assertIs(phase.observation, admission)
            self.assertIs(phase._initial, initial)
            self.assertIsNone(session._expected_history)
            self.assertIsNone(session.personal_turns._expected_history)
            with patch.object(session.personal_turns, "get", wraps=session.personal_turns.get):
                self.assertIs(adapter.acquire(session, request, identity=identity), NotImplemented)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["optional_context_graph"]["product"]["execute"], 1)

    def test_optional_context_history_rejects_missing_foreign_and_enrolled_observation(self):
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageUnavailable,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        owner, request = self.context_request()
        provider = self._optional_context_history_provider(owner)
        with (
            provider.phase_session() as native,
            native.admitted_readback_transaction() as (session, _, _),
        ):
            phase = session.transactions._storage_phase
            observation = phase.observation
            adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
            identity = session.local_identity.read()
            enrolled = replace(request.history, anchor_id=str(uuid4()), anchor_digest="a" * 64)
            foreign_identity = replace(request.history.identity, store_id=str(uuid4()))
            foreign = CoreHistoryAdmission(foreign_identity, foreign_identity.history_id)
            cases = [
                (None, request),
                (
                    replace(
                        observation,
                        revision=replace(
                            observation.revision,
                            artifact_digest="f" * 64,
                        ),
                    ),
                    request,
                ),
            ]
            for history in (enrolled, foreign):
                supplied = replace(
                    observation,
                    history=history,
                    revision=replace(observation.revision, identity=history.identity),
                    cursor=replace(
                        observation.cursor,
                        store_id=history.identity.store_id,
                        history_id=history.history_id,
                    ),
                )
                authority = replace(
                    request.authority,
                    history=history,
                    runtime_cursors=tuple(
                        replace(
                            cursor,
                            store_id=history.identity.store_id,
                            history_id=history.history_id,
                        )
                        for cursor in request.authority.runtime_cursors
                    ),
                )
                cases.append((supplied, replace(request, authority=authority)))
            for index, (supplied, selected) in enumerate(cases):
                with (
                    self.subTest(case=index),
                    patch.object(phase, "observation", supplied),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    adapter.acquire(session, selected, identity=identity)
            with (
                patch.object(session.personal_turns, "_expected_history", foreign),
                self.assertRaises(TransactionScopeError),
            ):
                adapter.acquire(session, request, identity=identity)
            self.assertIs(phase.observation, observation)
            self.assertIsNone(session._expected_history)
            self.assertIsNone(session.personal_turns._expected_history)

    def test_context_graph_preserves_explicit_enrolled_personal_history(self):
        from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        owner, request = self.context_request()
        provider = self._optional_context_history_provider(owner)
        module = import_module(f"branespace.data_layer.{self.dialect}.runtime.history")
        prefix = {
            "sqlite": "SQLite",
            "postgresql": "PostgreSQL",
            "mysql": "MySQL",
            "oracle": "Oracle",
            "sqlserver": "SQLServer",
        }[self.dialect]
        store_class = getattr(module, prefix + "HistoryStore")
        # Enrollment has its own persistence owner; a conversation writer
        # requires its prior admission to stay current through commit.
        fixture = getattr(self, "native_facts", getattr(self, "profile_native", None))
        writer = provider if fixture is None else fixture.provider(operator=True)
        with writer.session() as session, session.transactions.transaction() as scope:
            history = store_class(session._connection, session.transactions).enroll_anchor(
                CoreAnchorEnrollment(request.history.identity, str(uuid4()), "a" * 64),
                scope=scope,
            )
        provider = replace(provider, expected_history=history)
        request = replace(request, authority=replace(request.authority, history=history))
        with (
            provider.phase_session() as native,
            native.admitted_readback_transaction() as (session, _, admitted),
        ):
            self.assertEqual(admitted, history)
            self.assertIsNotNone(history.anchor_id)
            self.assertIsNone(history.transition_event_id)
            self.assertEqual(session._expected_history, history)
            self.assertEqual(session.personal_turns._expected_history, history)
            adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
            identity = session.local_identity.read()
            self.assertIsNot(adapter.acquire(session, request, identity=identity), NotImplemented)
            with (
                patch.object(session.personal_turns, "_expected_history", None),
                self.assertRaises(TransactionScopeError),
            ):
                adapter.acquire(session, request, identity=identity)
            self.assertEqual(session.personal_turns._expected_history, history)

    def test_context_graph_preserves_custom_readers(self):
        owner, request = self.context_request()
        with (
            owner.storage_provider.phase_session(
                readonly=True, expected_history=request.history
            ) as phase,
            phase.admitted_read() as (session, _),
        ):
            adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
            identity = session.local_identity.read()
            for reader, method in (
                (session.personal_turns, "get"),
                (session.ownership, "get_owned"),
                (session.branes, "get_brane"),
                (session.events, "get_event"),
            ):
                with (
                    self.subTest(method=method),
                    patch.object(reader, method, wraps=getattr(reader, method)),
                ):
                    self.assertIs(
                        adapter.acquire(session, request, identity=identity), NotImplemented
                    )
            personal_class = type(session.personal_turns)
        with (
            patch.object(personal_class, "get", side_effect=RuntimeError("custom personal reader")),
            self.assertRaisesRegex(RuntimeError, "custom personal reader"),
        ):
            owner.storage_provider.context_currentness_facts(request)

    def test_context_graph_does_not_hide_unexpected_canonical_lifecycle(self):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        owner, request = self.context_request()
        owner.require_closed_facts(owner.storage_provider.context_currentness_facts(request))
        with self.reopen().session() as writer, writer.transaction() as scope:
            previous = writer.events.get_event(request.owner.claimed.latest_event_id)
            writer.events.append_in_current_transaction(
                scope=scope,
                event_type=previous.event_type,
                actor_id=previous.actor_id,
                source=previous.source,
                payload=dict(previous.payload),
            )
        with self.assertRaises(AgentSessionTurnValidationError):
            owner.storage_provider.context_currentness_facts(request)

    def test_conversation_facts_retain_only_raw_state_and_observe_revocation(self):
        owner, request = self.context_request()
        provider = owner.storage_provider
        facts = provider.context_currentness_facts(request)
        self.assertEqual(owner.require_closed_facts(facts), self.profile.record)
        self.assertIsNot(facts.request, request)
        self.assertEqual(facts.authority.scoped_grants[0].record.status.value, "active")
        for changed in (
            replace(facts.owner, turn=replace(facts.owner.turn, turn_id=str(uuid4()))),
            replace(
                facts.owner, profile=replace(facts.owner.profile, preset_id="preset_" + uuid4().hex)
            ),
        ):
            with self.assertRaises(ValueError):
                owner.require_closed_facts(replace(facts, owner=changed))
        # Warm the private fixed-read transport independently of its steady probe.
        provider.context_currentness_facts(replace(request, acquisition_id=str(uuid4())))
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled(), meter.measure("context_current"):
            repeated = provider.context_currentness_facts(
                replace(request, acquisition_id=str(uuid4())),
            )
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(owner.require_closed_facts(repeated), self.profile.record)
        self.assertIsNot(repeated.owner.turn, facts.owner.turn)
        if self.dialect in {"sqlite", "postgresql"}:
            self.assertEqual(meter.report()["windows"]["context_current"]["product"]["execute"], 1)
        object.__setattr__(facts.owner.turn, "reason", "caller mutation must not survive")
        self.revoke_model()
        revoked = provider.context_currentness_facts(request)
        self.assertEqual(revoked.owner.turn, request.owner.claimed)
        self.assertEqual(revoked.authority.scoped_grants[0].record.status.value, "revoked")
        self.assertGreater(
            revoked.authority.scoped_grants[0].event_revision,
            repeated.authority.scoped_grants[0].event_revision,
        )

    def test_context_request_does_not_inherit_another_private_principal(self):
        owner, request = self.context_request()
        owner.storage_provider.context_currentness_facts(request)
        foreign = replace(request, principal=PrincipalScope(str(uuid4()), str(uuid4())))
        with self.assertRaises(ValueError):
            facts = owner.storage_provider.context_currentness_facts(foreign)
            owner.require_closed_facts(facts)
