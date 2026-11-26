"""Closed context facts preserve private ownership and fresh callback authority."""

import os
import unittest
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context.provider import BoundCompactionProvider
from branespace.app.services.models.context.sources import ConversationContextOwner
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.models.currentness import ContextCurrentnessRequest
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    CurrentnessFactsContract,
    _NativeFactsFixture,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.models.context_publication import (
    assert_cold_model_and_context_facts_use_fixed_acquisition,
    assert_model_disclosure_reads_scoped_grants_context_and_admission_together,
)


class ContextFactsContract(SelectedWorkerFixture):
    retaining_facts_provider = CurrentnessFactsContract.retaining_facts_provider

    def test_model_metadata_uses_bounded_queries_and_preserves_grant_chunking(self):
        from importlib import import_module

        from branespace.data_layer.agent_custody.currentness.grants import acquire_grants
        from branespace.data_layer.agent_custody.currentness.read import _read_model_facts

        request = CurrentnessFactsContract.request_facts(self)
        request = replace(
            request,
            grants=request.grants
            + tuple(
                replace(request.grants[0], capability_name=f"fixture.absent.{index}")
                for index in range(17)
            ),
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with self.storage.read("fixture_complete_metadata") as phase:
            session = phase.session
            expected_profile = session.agent_profile_presets.get(request.expected_profile.preset_id)
            expected_grants = acquire_grants(session, request.grants, dialect=self.dialect)
            profile_changes = session.preparation_changes.read(cursor=request.profile_cursor)
            runtime_changes = session.preparation_changes.read(
                cursor=request.runtime_cursor, runtime_only=True
            )
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            with meter.enabled(), meter.measure("complete_metadata"):
                facts = _read_model_facts(
                    session, request, dialect=self.dialect, graph_adapter=adapter
                )
        self.assertEqual(facts.profile, expected_profile)
        self.assertEqual(facts.grants, expected_grants)
        self.assertEqual(
            (facts.profile_changes, facts.runtime_changes), (profile_changes, runtime_changes)
        )
        self.assertEqual(tuple(item.selector for item in facts.grants), request.grants)
        self.assertEqual(facts.grants[0].record.status.value, "active")
        self.assertTrue(all(item.record is None for item in facts.grants[1:]))
        report = meter.report()
        self.assertTrue(report["valid"])
        # One graph query, one profile/frontier/16-grant query and one remaining
        # grant chunk. Native transaction controls are accounted separately.
        payload_calls = [
            call
            for call in report["calls"]
            if call["method"] == "execute"
            and not call["fixture"]
            and not call["driver_internal"]
            and any(
                site.startswith("branespace/data_layer/agent_custody/currentness/parents.py:")
                and site.endswith(":_read")
                for site in call["sites"]
            )
        ]
        self.assertEqual(len(payload_calls), 3)

    def test_composed_metadata_keeps_changed_and_invalid_cursor_semantics(self):
        from branespace.kernel.domain.extensions.plugin_settings import (
            PLUGIN_SETTINGS_EVENT_SOURCE,
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
        )

        request = CurrentnessFactsContract.request_facts(self)
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                source=PLUGIN_SETTINGS_EVENT_SOURCE,
                actor_id=None,
                payload={"plugin_id": "fixture.metadata"},
            )
        for selected in (
            request,
            replace(
                request,
                profile_cursor=replace(
                    request.profile_cursor,
                    event_id=str(uuid4()),
                ),
            ),
        ):
            with self.subTest(cursor=selected.profile_cursor):
                facts = self.provider.function_tool_currentness_facts(selected)
                with self.storage.read("fixture_metadata_changes") as phase:
                    expected = phase.session.preparation_changes.read(
                        cursor=selected.profile_cursor
                    )
                    runtime = phase.session.preparation_changes.read(
                        cursor=selected.runtime_cursor, runtime_only=True
                    )
                self.assertEqual(facts.profile_changes, expected)
                self.assertEqual(facts.runtime_changes, runtime)
                self.assertFalse(runtime.invalidate_all)
                self.assertEqual(runtime.changed_keys, frozenset())
                if selected is request:
                    self.assertEqual(
                        expected.changed_keys, frozenset({("plugin", "fixture.metadata")})
                    )
                else:
                    self.assertTrue(expected.invalidate_all)

    def test_model_context_reuses_only_its_same_cut_agent_profile(self):
        from .test_preparation import model_context_reuses_only_its_same_cut_agent_profile

        model_context_reuses_only_its_same_cut_agent_profile(self)

    def test_model_context_keeps_supplied_agent_profile_reader(self):
        from .test_preparation import model_context_keeps_supplied_agent_profile_reader

        model_context_keeps_supplied_agent_profile_reader(self)

    def test_model_context_rejects_profile_fact_from_another_phase(self):
        from .test_preparation import model_context_rejects_profile_fact_from_another_phase

        model_context_rejects_profile_fact_from_another_phase(self)

    def test_model_context_keeps_family_filter(self):
        from .test_preparation import model_context_keeps_family_filter

        model_context_keeps_family_filter(self)

    def test_model_and_context_facts_share_one_fresh_acquisition(self):
        from branespace.data_layer.agent_custody.currentness import read

        model_request = CurrentnessFactsContract.request_facts(self)
        owner, context_request = self.context_request(model_request)
        provider = owner.storage_provider
        model = provider.function_tool_currentness_facts(model_request)
        context = provider.context_currentness_facts(context_request)
        request = replace(model_request, context=context_request)
        with (
            patch.object(
                read,
                "retained_currentness_acquisition",
                wraps=read.retained_currentness_acquisition,
            ) as acquire,
            patch.object(
                type(provider),
                "context_currentness_facts",
                side_effect=AssertionError("separate read"),
            ),
            patch.object(
                read,
                "_read_model_facts",
                side_effect=AssertionError("repeated unchanged model facts"),
            ),
        ):
            joint = provider.function_tool_currentness_facts(request)
        self.assertEqual(acquire.call_count, 1)
        self.assertEqual(replace(joint, request=model_request, context=None), model)
        self.assertEqual(joint.context, context)
        self.assertEqual(owner.require_closed_facts(joint.context), self.profile.record)
        self.assertIsNot(joint.context.request, context_request)
        fresh = replace(
            request,
            acquisition_id=str(uuid4()),
            context=replace(context_request, acquisition_id=str(uuid4())),
        )
        provider.function_tool_currentness_facts(fresh)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled(), meter.measure("joint"):
            warm = provider.function_tool_currentness_facts(fresh)
        with meter.enabled(), meter.measure("model"):
            provider.function_tool_currentness_facts(model_request)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(
            report["windows"]["joint"]["product"]["execute"],
            report["windows"]["model"]["product"]["execute"],
        )
        if self.dialect in {"sqlite", "postgresql"}:
            self.assertEqual(report["windows"]["joint"]["product"]["execute"], 1)
        self.assertEqual(warm.context.request, fresh.context)
        self.assertEqual(warm.request, fresh)
        object.__setattr__(warm.context.owner.turn, "reason", "caller mutation")
        self.assertEqual(
            provider.function_tool_currentness_facts(fresh).context.owner.turn,
            context_request.owner.claimed,
        )
        self.revoke_model()
        with meter.enabled(), meter.measure("after_revocation"):
            changed = provider.function_tool_currentness_facts(fresh)
        self.assertEqual(changed.grants[0].record.status.value, "revoked")
        self.assertEqual(changed.context.authority.scoped_grants[0].record.status.value, "revoked")
        if self.dialect in {"sqlite", "postgresql"}:
            self.assertEqual(meter.report()["windows"]["after_revocation"]["product"]["execute"], 1)

    def test_composed_context_selectors_cannot_alias_retained_facts(self):
        from branespace.data_layer.agent_custody.currentness import read

        model_request = CurrentnessFactsContract.request_facts(self)
        owner, context_request = self.context_request(model_request)
        provider = owner.storage_provider
        request = replace(model_request, context=context_request)
        provider.function_tool_currentness_facts(request)
        changed = replace(
            request,
            context=replace(
                context_request, authority=replace(context_request.authority, scoped_grants=())
            ),
        )
        with patch.object(
            read, "read_context_currentness", wraps=read.read_context_currentness
        ) as cold:
            self.assertEqual(
                provider.function_tool_currentness_facts(changed).context.authority.scoped_grants,
                (),
            )
        self.assertEqual(cold.call_count, 1)
        for invalid in (
            replace(context_request, principal=PrincipalScope(str(uuid4()), str(uuid4()))),
            replace(
                context_request,
                owner=replace(
                    context_request.owner,
                    claimed=replace(context_request.owner.claimed, turn_id=str(uuid4())),
                ),
            ),
            replace(
                context_request,
                owner=replace(context_request.owner, generation_id="another-process"),
            ),
        ):
            with self.subTest(context=invalid), self.assertRaises(ValueError):
                replace(request, context=invalid)

    def test_composed_facts_fail_together_after_cleanup_or_projection_change(self):
        from branespace.data_layer.agent_custody.currentness import read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        model = CurrentnessFactsContract.request_facts(self)
        owner, context = self.context_request(model)
        provider, request = owner.storage_provider, replace(model, context=context)
        provider.function_tool_currentness_facts(request)
        with (
            patch.object(
                read,
                "retained_currentness_acquisition",
                side_effect=TransactionScopeError("cleanup failed"),
            ),
            self.assertRaisesRegex(TransactionScopeError, "cleanup failed"),
        ):
            provider.function_tool_currentness_facts(request)
        with patch.object(
            read, "read_context_currentness", wraps=read.read_context_currentness
        ) as cold:
            provider.function_tool_currentness_facts(request)
        self.assertEqual(cold.call_count, 1)
        with self.reopen().session() as writer, writer.transaction():
            before = writer.events.head_sequence()
            OwnershipObservationContract.delete_projection(self, writer, context.conversation_id)
            self.assertEqual(writer.events.head_sequence(), before)
        with self.assertRaises(ValueError):
            owner.require_closed_facts(provider.function_tool_currentness_facts(request).context)

    def test_cold_model_and_context_facts_use_fixed_acquisition(self):
        assert_cold_model_and_context_facts_use_fixed_acquisition(self)

    def test_earlier_context_claim_reads_current_run_and_turn_in_one_acquisition(self):
        model = CurrentnessFactsContract.request_facts(self)
        owner, context = self.context_request(model)
        # Dispatch records the Run after the Context owner captured the claim.
        earlier = replace(
            model.expected_turn,
            agent_run_invocation_id=None,
            job_id=None,
            run_id=None,
            revision=model.expected_turn.revision - 1,
        )
        owner = replace(owner, claimed=earlier)
        request = replace(
            model,
            context=replace(context, owner=owner.currentness_selector(), fresh_authority=True),
        )
        provider = owner.storage_provider
        provider.function_tool_currentness_facts(request)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled(), meter.measure("dispatched"):
            current = provider.function_tool_currentness_facts(request)
        self.assertEqual(current.context.owner.turn, model.expected_turn)
        self.assertEqual(current.private_turn, model.expected_turn)
        self.assertEqual(owner.require_closed_facts(current.context), model.expected_profile)
        if self.dialect in ("sqlite", "postgresql"):
            self.assertEqual(meter.report()["windows"]["dispatched"]["product"]["execute"], 1)

    def context_request(self, model_request=None):
        original = (
            model_request
            if model_request is not None
            else CurrentnessFactsContract.request_facts(self)
        )
        owner = ConversationContextOwner(
            self.retaining_facts_provider(),
            original.expected_principal,
            original.expected_turn,
            original.expected_turn.claimed_generation_id,
            profile_record=original.expected_profile,
        )
        request = ContextCurrentnessRequest(
            str(uuid4()),
            RuntimeAuthorityRequest(
                original.history,
                (original.runtime_cursor,),
                (),
                original.grants,
                include_identity=True,
            ),
            owner.principal,
            owner.conversation_id,
            owner.currentness_selector(),
        )
        return owner, request

    def test_model_disclosure_reads_scoped_grants_context_and_admission_together(self):
        assert_model_disclosure_reads_scoped_grants_context_and_admission_together(
            self, root=Path(__file__).resolve().parents[4]
        )

    def test_context_graph_matches_original_readers_in_one_statement(self):
        from branespace.data_layer.agent_custody.context_currentness.read import _owner_facts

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
        from .test_preparation import fixed_join_checks_substituted_readers_and_keeps_outer_boundary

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
        from branespace.data_layer.agent_custody.context_currentness.read import _owner_facts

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

    def test_projection_only_change_and_failed_cleanup_cannot_reuse_context(self):
        from branespace.data_layer.agent_custody.context_currentness import read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        owner, request = self.context_request()
        provider = owner.storage_provider
        provider.context_currentness_facts(request)
        with (
            patch.object(
                read,
                "retained_currentness_acquisition",
                side_effect=TransactionScopeError("cleanup failed"),
            ),
            self.assertRaisesRegex(TransactionScopeError, "cleanup failed"),
        ):
            provider.context_currentness_facts(request)
        with patch.object(read, "_owner_facts", wraps=read._owner_facts) as cold:
            provider.context_currentness_facts(request)
        self.assertEqual(cold.call_count, 1)
        with self.reopen().session() as writer, writer.transaction():
            before = writer.events.head_sequence()
            OwnershipObservationContract.delete_projection(self, writer, request.conversation_id)
            self.assertEqual(writer.events.head_sequence(), before)
        with self.assertRaises(ValueError):
            owner.require_closed_facts(provider.context_currentness_facts(request))

    def test_routing_context_facts_keep_independent_classifier_and_compaction_grants(self):
        from branespace.app.services.governance.connection_context.compaction import (
            CompactionProviderContext,
        )
        from branespace.app.services.governance.connection_context.queries import _OperationScope
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.compaction import ContextSourceSpan, ContextUnit
        from branespace.kernel.services.capabilities.context_compaction import CompactionOperation
        from tests.integration.agents.routing.runtime_fixture import (
            ROUTER_AVAILABLE,
            RuntimeFixture,
        )
        from tests.unit.models.context.test_provider_preparation import ProviderPreparationTests

        if not ROUTER_AVAILABLE:
            self.skipTest("first-party routing source required")
        personal, _ = self.context_request()
        fixture = RuntimeFixture(storage_provider=personal.storage_provider)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        owner = fixture.context_source(("Native routing context.",)).context_owner
        guards, effects = [], []
        compactor = BoundCompactionProvider(
            home=fixture.home,
            roots=(fixture.root,),
            runtime=fixture.runtime,
            storage_provider=fixture.storage_provider,
            caller_plugin_id=owner.binding.plugin_id,
            command_origin="local.http",
            read_model_current=lambda request: guards.append(True),
            context_owner=owner,
        )

        def native_measurement(request, context):
            effects.append(request)
            self.fail("Revoked routing authority reached native measurement.")

        # Use the real disclosure owner. A bare effects.append callback bypasses
        # the ModelMeasurementSession contract used by application composition.
        measurement, payload = ProviderPreparationTests.measurement_session(
            self,
            native_measurement,
            compactor.require_current,
        )
        units = tuple(
            ContextUnit(
                "unit" + str(index),
                "history",
                "user",
                (ContextSourceSpan("source" + str(index), "r1", 0, 7),),
                True,
                True,
            )
            for index in range(32)
        )
        operation = CompactionOperation(
            operation_id="operation",
            units=units,
            budget=None,
            summary_output_limit=None,
            measure=lambda selected: measurement.prepare(payload).measurement,
            summary_fits=lambda *_: True,
            summarize=lambda *_: "summary",
            require_current=compactor.require_current,
            progress=lambda *_: None,
            publish=lambda *_: None,
        )
        scope = _OperationScope(authority_guard=compactor.require_current)
        self.addCleanup(scope.invalidate)
        context = CompactionProviderContext(operation, scope)
        guards.clear()  # Selection construction has its own earlier admission.
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled(), meter.measure("supplied_metadata"):
            for unit in units:
                self.assertTrue(context.is_compactable(unit.handle))
                self.assertTrue(context.is_splittable(unit.handle))
                self.assertEqual(context.request_size((unit.handle,)), 7)
            self.assertEqual(context.request_size(tuple(unit.handle for unit in units)), 224)
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["calls"], [])
        self.assertEqual(guards, [])
        fixture.revoke("classifier_model")
        self.assertTrue(context.is_compactable(units[0].handle))
        with self.assertRaises(ContextBudgetError):
            context.measure((units[0].handle,))
        self.assertFalse(effects)


class SQLiteContextFactsTests(ContextFactsContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextFactsTests(ContextFactsContract, unittest.TestCase):
    dialect = "postgresql"

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class MySQLContextFactsTests(_NativeFactsFixture, ContextFactsContract, MySQLRestoreFixture):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleContextFactsTests(_NativeFactsFixture, ContextFactsContract, OracleRestoreFixture):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerContextFactsTests(
    _NativeFactsFixture, ContextFactsContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture


class ClosedContextApplicationTests(unittest.TestCase):
    def test_cold_warm_and_changed_context_facts_use_one_native_snapshot(self):
        from tests.integration.extensions.authorization.costs.acquisition_fence import (
            AcquisitionFence,
        )

        meter = AcquisitionFence(
            strict=True, budget_rows=("facts.cold", "facts.warm", "facts.revoked")
        )
        case = SQLiteContextFactsTests("test_model_and_context_facts_share_one_fresh_acquisition")
        # Install before fixture transport creation; only the three named calls
        # enter a measured turn. Setup, revocation and cleanup remain outside it.
        with meter.enabled():
            case.setUp()
            try:
                model = CurrentnessFactsContract.request_facts(case)
                owner, context = case.context_request(model)
                provider = owner.storage_provider
                request = replace(model, context=context)
                for index, state in enumerate(("cold", "warm", "revoked"), 1):
                    if state == "revoked":
                        case.revoke_model()
                    with (
                        self.subTest(state=state),
                        meter.turn(provider),
                        meter.operation(
                            "context.facts",
                            owner=self,
                            provider=provider,
                            budget_row="facts." + state,
                        ),
                    ):
                        facts = provider.function_tool_currentness_facts(request)
                    report = meter.acquisition_report()
                    for count in ("acquisitions", "database_units", "cuts"):
                        self.assertEqual(report["counts"][count], index)
                    self.assertEqual(report["violations"], [])
                    self.assertEqual(
                        facts.grants[0].record.status.value,
                        "revoked" if state == "revoked" else "active",
                    )
            finally:
                case.tearDown()
                case.doCleanups()

    def test_empty_host_tool_exchange_does_not_open_retention_writer(self):
        from branespace.app.services.models.context.tool_retention import RetainedToolContext
        from tests.integration.agents.function_tools.storage.test_launch import SQLiteLaunchTests

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        with (
            patch.object(
                RetainedToolContext,
                "_retain_units",
                side_effect=AssertionError("empty source retention writer"),
            ),
        ):
            case.test_public_launch_returns_only_a_committed_selected_run()

    def test_empty_exchange_never_dispatches_a_retention_callback(self):
        from branespace.app.services.models.context.tool_retention import RetainedToolContext
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        units, denied = RetainedToolContext.units, []

        def forbidden_callback(*args, **kwargs):
            denied.append(True)
            raise ContextBudgetError("empty retention cannot dispatch a callback")

        def substituted(owner, exchange, **values):
            self.assertEqual(len(exchange), 0)
            return units(owner, exchange, **dict(values, require_authority=forbidden_callback))

        with (
            patch.object(RetainedToolContext, "units", substituted),
            patch.object(
                RetainedToolContext,
                "_retain_units",
                side_effect=AssertionError("empty source retention writer"),
            ),
        ):
            case.test_public_launch_returns_only_a_committed_selected_run()
        self.assertEqual(denied, [])

    def test_custom_exchange_is_rejected_before_iteration_or_retention(self):
        from branespace.app.services.models.context.tool_retention import RetainedToolContext
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        iterated, retained = [], []
        retain, units = RetainedToolContext._retain_units, RetainedToolContext.units

        class CustomEmpty(tuple):
            def __iter__(self):
                iterated.append(True)
                return super().__iter__()

        def custom_exchange(owner, exchange, **values):
            self.assertEqual(len(exchange), 0)
            return units(owner, CustomEmpty(), **values)

        def observed(owner, *args, **values):
            retained.append(True)
            return retain(owner, *args, **values)

        with (
            patch.object(RetainedToolContext, "units", custom_exchange),
            patch.object(RetainedToolContext, "_retain_units", observed),
        ):
            result = execute_function_tool_cli_launch(case.consume())
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(iterated, [])
        self.assertEqual(retained, [])
        self.assertEqual(case.source.requests(), [])

    def test_actual_public_launch_uses_closed_context_and_keeps_one_model_effect(self):
        from tests.integration.agents.function_tools.storage.test_launch import SQLiteLaunchTests

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        observations = []
        acquire = type(case.provider).function_tool_currentness_facts

        def observed(provider, request):
            if request.context is not None:
                observations.append(request.context)
            return acquire(provider, request)

        with (
            patch.object(type(case.provider), "function_tool_currentness_facts", observed),
            patch.object(
                type(case.provider),
                "context_currentness_facts",
                side_effect=AssertionError("redundant standalone context acquisition"),
            ),
        ):
            case.test_public_launch_returns_only_a_committed_selected_run()
        self.assertGreater(len(observations), 1)

    def test_compaction_revoke_after_outer_callback_denies_before_model_effect(self):
        from dataclasses import asdict

        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        calls = []
        acquire = type(case.provider).function_tool_currentness_facts

        def revoke_before_acquisition(provider, request):
            if request.context is not None:
                calls.append(request.context)
            if request.context is not None and len(calls) == 2:
                selector = next(
                    value
                    for value in request.context.authority.scoped_grants
                    if value.capability_name == "context.compact"
                )
                with provider.session() as writer:
                    ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer.transactions,
                    ).revoke(**asdict(selector), actor_id="fixture")
            return acquire(provider, request)

        with patch.object(
            type(case.provider), "function_tool_currentness_facts", revoke_before_acquisition
        ):
            custody = case.consume()
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(case.source.requests(), [])

    def test_context_fact_policy_cannot_be_bypassed_by_joint_acquisition(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        initialize, denied = BoundCompactionProvider.__init__, []

        def custom_callback(bound, **arguments):
            initialize(bound, **arguments)
            original = bound.require_facts

            def require_extra_policy(facts, **options):
                original(facts, **options)
                denied.append(True)
                raise ContextBudgetError("fixture custom context policy denied")

            bound.require_facts = require_extra_policy

        with patch.object(BoundCompactionProvider, "__init__", custom_callback):
            custody = case.consume()
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertTrue(denied)
        self.assertEqual(case.source.requests(), [])

    def test_compaction_revoked_by_last_host_callback_blocks_model_entry(self):
        self._assert_revoked_before_model_entry("context.compact")

    def test_model_revoked_by_last_host_callback_blocks_model_entry(self):
        self._assert_revoked_before_model_entry("model.infer")

    def _assert_revoked_before_model_entry(self, capability):
        from dataclasses import asdict

        from branespace.app.services.agents.tools.execution import model
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        selectors, revoked = [], []
        acquire = type(case.provider).function_tool_currentness_facts
        capture = model.capture_model_input

        def observed(provider, request):
            if request.context is not None:
                grants = (*request.grants, *request.context.authority.scoped_grants)
                selectors.append(
                    next(value for value in grants if value.capability_name == capability)
                )
            return acquire(provider, request)

        def revoke_before_entry(*args, **kwargs):
            capture(*args, **kwargs)
            with case.provider.session() as writer:
                ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer.transactions,
                ).revoke(**asdict(selectors[-1]), actor_id="fixture")
            revoked.append(True)

        with (
            patch.object(type(case.provider), "function_tool_currentness_facts", observed),
            patch.object(model, "capture_model_input", revoke_before_entry),
        ):
            result = execute_function_tool_cli_launch(case.consume())
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(revoked, [True])
        self.assertEqual(case.source.requests(), [])

    def test_context_and_profile_fact_policies_are_both_dispatched(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        for target, method in (
            (BoundCompactionProvider, "require_facts"),
            (ConversationContextOwner, "require_closed_facts"),
        ):
            with self.subTest(authority=target.__name__):
                case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
                self.addCleanup(case.doCleanups)
                case.setUp()
                self.addCleanup(case.tearDown)
                original = getattr(target, method)
                current = BoundCompactionProvider.require_current
                state = {"active": False, "denied": []}

                def marked(owner, _current=current, _state=state):
                    _state["active"] = True
                    try:
                        return _current(owner)
                    finally:
                        _state["active"] = False

                def additional_authority(owner, facts, _original=original, _state=state, **options):
                    result = _original(owner, facts, **options)
                    if _state["active"]:
                        _state["denied"].append(True)
                        raise ContextBudgetError("fixture substituted authority denied")
                    return result

                with (
                    patch.object(target, method, additional_authority),
                    patch.object(BoundCompactionProvider, "require_current", marked),
                ):
                    custody = case.consume()
                    self.addCleanup(case.sessions.close)
                    result = execute_function_tool_cli_launch(custody)
                self.assertNotEqual(result.state, "succeeded")
                self.assertEqual(state["denied"], [True])
                self.assertEqual(case.source.requests(), [])

    def test_actual_routing_context_keeps_exact_grants_and_selected_profile(self):
        from tests.integration.agents.routing.runtime_fixture import (
            ROUTER_AVAILABLE,
            RuntimeFixture,
        )

        if not ROUTER_AVAILABLE:
            self.skipTest("first-party routing source required")
        fixture = RuntimeFixture()
        owner = getattr(fixture.storage_provider, "connection_owner", None)
        if owner is not None:
            self.addCleanup(owner.close)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        observations = []
        acquire = type(fixture.storage_provider).context_currentness_facts

        def observed(provider, request):
            observations.append(request)
            return acquire(provider, request)

        with patch.object(type(fixture.storage_provider), "context_currentness_facts", observed):
            result = fixture.invoke()
            self.assertEqual(
                (result.state, result.target_alias), ("selected", "act"), result.reason_code
            )
            self.assertGreater(len(observations), 1)
            self.assertEqual(len(fixture.model_calls()), 1)
            fixture.revoke("classifier_model")
            result = fixture.invoke()
            self.assertNotEqual(result.state, "selected")
            self.assertIsNone(result.target_alias)
            self.assertEqual(len(fixture.model_calls()), 1)

    def test_model_policy_rejection_prevents_context_fact_acquisition(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        initialize = BoundCompactionProvider.__init__
        denied = []

        def install_callback(bound, **arguments):
            initialize(bound, **arguments)

            def denied_model(request):
                denied.append(True)
                raise ContextBudgetError("fixture model authority denied")

            bound._model_current = denied_model

        with (
            patch.object(BoundCompactionProvider, "__init__", install_callback),
            patch.object(
                type(case.provider),
                "context_currentness_facts",
                side_effect=AssertionError("replaced callback cannot use fixed facts"),
            ) as facts,
        ):
            custody = case.consume()
            self.addCleanup(case.sessions.close)
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(denied, [True])
        self.assertEqual(facts.call_count, 0)
        self.assertEqual(case.source.requests(), [])

    def test_composed_model_callback_rechecks_context_authority(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from tests.integration.agents.function_tools.storage.test_launch import (
            SQLiteLaunchTests,
            execute_function_tool_cli_launch,
        )

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        initialize, denied = BoundCompactionProvider.__init__, []

        def install_callback(bound, **arguments):
            initialize(bound, **arguments)
            current, authority = bound._model_current, bound.require_facts
            self.assertIsNotNone(current)

            def additional_authority(facts, **options):
                authority(facts, **options)
                denied.append(True)
                raise ContextBudgetError("fixture replaced authority denied")

            def replaced_during_model_callback(request):
                facts = current(request)
                bound.require_facts = additional_authority
                return facts

            bound._model_current = replaced_during_model_callback

        with patch.object(BoundCompactionProvider, "__init__", install_callback):
            result = execute_function_tool_cli_launch(case.consume())
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(denied, [True])
        self.assertEqual(case.source.requests(), [])
