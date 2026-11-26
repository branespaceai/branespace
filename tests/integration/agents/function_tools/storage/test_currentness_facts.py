"""Closed selected Run facts retain canonical guards and release native custody."""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.ports.tools.currentness import FunctionToolCurrentnessRequest
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import (
    InvocationRowsContract,
    SelectedWorkerFixture,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class CurrentnessFactsContract(InvocationRowsContract, SelectedWorkerFixture):
    def request_facts(self):
        self.arrange()
        self.execute()
        with self.storage.read("fixture_currentness_request") as phase:
            session = phase.session
            turn = session.function_tool_turns.for_run(
                job_id=self.claim.job.id,
                run_id=self.claim.run.id,
            ).turn
            identity = session.local_identity.read()
            cursor = session.preparation_changes.read().cursor
            moves = session.runtime.list_moves_for_run(self.claim.run.id)
        model_scope = self.admission.model_scope
        grant = ScopedPermissionGrant(
            self.identity.agent_provider_plugin_id,
            "model.infer",
            RiskClass.HIGH,
            model_scope.schema_id,
            model_scope.digest,
        )
        return FunctionToolCurrentnessRequest(
            acquisition_id=str(uuid4()),
            history=self.history,
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            delegation_id=self.claim.delegation.delegation_id,
            expected_profile=self.profile.record,
            expected_turn=turn,
            expected_principal=PrincipalScope(identity.principal_id, identity.private_space_id),
            expected_moves=moves,
            model_policy=self.prepared.model_policy,
            model_round_ordinal=1,
            grants=(grant,),
            profile_cursor=cursor,
            profile_dependencies=frozenset({("profile", self.profile.record.preset_id)}),
            runtime_cursor=cursor,
        )

    def test_detached_acquisition_matches_parents_and_observes_next_revocation(self):
        from branespace.data_layer.agent_custody.currentness.grants import acquire_grants

        request = self.request_facts()
        facts = self.provider.function_tool_currentness_facts(request)
        self.assertEqual(facts.request, request)
        self.assertIsNot(facts.request, request)
        self.assertEqual(facts.history, self.history)
        self.assertEqual(facts.moves, request.expected_moves)
        self.assertEqual(facts.private_turn, request.expected_turn)
        self.assertEqual(facts.turn.turn, request.expected_turn)
        self.assertEqual(facts.profile, self.profile.record)
        self.assertEqual(facts.grants[0].record.status.value, "active")
        with self.storage.read("fixture_facts_compare") as phase:
            self.assertEqual(facts.job, phase.session.runtime.get_job(request.job_id))
            self.assertEqual(facts.run, phase.session.runtime.get_run(request.run_id))
            self.assertEqual(
                facts.delegation,
                phase.session.sequential_delegations.get(
                    request.delegation_id,
                ),
            )
            # Every selector survives a native statement-size chunk boundary;
            # missing permissions remain missing facts rather than being omitted.
            selectors = request.grants + tuple(
                replace(request.grants[0], capability_name=f"fixture.absent.{i}") for i in range(17)
            )
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("grant_set"):
                values = acquire_grants(phase.session, selectors, dialect=self.dialect)
            self.assertEqual(tuple(value.selector for value in values), selectors)
            self.assertEqual(values[0], facts.grants[0])
            self.assertTrue(
                all(value.record is None and value.event_revision is None for value in values[1:])
            )
            self.assertTrue(meter.report()["valid"])
            self.assertEqual(meter.report()["windows"]["grant_set"]["product"]["execute"], 2)
        self.assert_grant_phase_reads(request, provider=self.retaining_facts_provider())
        original = facts.job.payload.copy()
        object.__setattr__(
            facts.job, "payload", dict(original, fixture_consumer="must not survive")
        )
        self.revoke_model()
        later = self.provider.function_tool_currentness_facts(request)
        self.assertEqual(later.job.payload, original)
        self.assertEqual(later.grants[0].record.status.value, "revoked")
        self.assertGreater(later.grants[0].event_revision, facts.grants[0].event_revision)
        self.assertEqual(facts.grants[0].record.status.value, "active")

    def test_complete_graph_matches_original_readers_and_keeps_unexpected_tail(self):
        from importlib import import_module

        from branespace.data_layer.agent_custody.currentness.parents import acquire_parents
        from branespace.data_layer.agent_custody.currentness.turns import acquire_turns

        request = self.request_facts()
        with self.provider.session() as writer, writer.transaction():
            extra = writer.runtime.create_move(
                run_id=request.run_id,
                move_type="fixture.unexpected",
                payload={},
            )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.storage.read("fixture_complete_graph") as phase:
            session = phase.session
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            parents = acquire_parents(session, request, dialect=self.dialect)
            turn, private = acquire_turns(session, request)
            identity = session.local_identity.read()
            ownership = session.ownership.get_owned(
                request.expected_turn.conversation_id,
                request.expected_principal,
            )
            with meter.enabled(), meter.measure("complete_graph"):
                graph, actual_private, actual_ownership = adapter.acquire_currentness(
                    session, request
                )
            self.assertEqual((*graph.parents, graph.moves, graph.move_prefix), parents)
            self.assertEqual(graph.moves, (*request.expected_moves, extra))
            self.assertEqual(graph.turn, turn)
            self.assertEqual(graph.identity, identity)
            self.assertEqual((actual_private, actual_ownership), (private, ownership))
            with patch.object(session.ownership, "get_owned", wraps=session.ownership.get_owned):
                self.assertIs(adapter.acquire_currentness(session, request), NotImplemented)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["complete_graph"]["product"]["execute"], 1)
        facts = self.storage.currentness_facts(request)
        self.assertEqual(facts.moves, (*request.expected_moves, extra))
        with self.assertRaises(ValueError):
            self.outer._selected.require_closed_facts(facts, request=request)

    def test_parent_acquisition_is_one_statement_and_exposes_unexpected_tail(self):
        from branespace.data_layer.agent_custody.currentness.parents import acquire_parents

        request = self.request_facts()
        with self.provider.session() as writer, writer.transaction():
            extra = writer.runtime.create_move(
                run_id=request.run_id,
                move_type="fixture.unexpected",
                payload={},
            )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.read("fixture_prefix_query") as phase,
            meter.enabled(),
            meter.measure("parents"),
        ):
            _, _, _, moves, _ = acquire_parents(phase.session, request, dialect=self.dialect)
            self.assertEqual(
                acquire_parents(phase.session, request, dialect=self.dialect)[3], moves
            )
        self.assertEqual(moves, (*request.expected_moves, extra))
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["windows"]["parents"]["product"]["execute"], 1)

    def test_private_turn_join_reuses_only_its_original_native_acquisition(self):
        from branespace.data_layer.agent_custody.currentness.turns import acquire_turns
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        request = self.request_facts()
        with self.storage.read("fixture_private_turn_join") as phase:
            session, expected = phase.session, request.expected_turn
            personal = session.personal_turns
            original = personal.list_for_conversation(
                conversation_id=expected.conversation_id,
                after_sequence=expected.accepted_event_sequence - 1,
                limit=1,
                principal_scope=request.expected_principal,
                allowed_profiles=(expected.execution_profile,),
            )
            with patch.object(personal, "_read", side_effect=AssertionError("duplicate turn read")):
                turn, private = acquire_turns(session, request)
            self.assertEqual(private, original[0])
            self.assertEqual(private, turn.turn)
            self.assertIsNot(private, turn.turn)
            with (
                patch.object(personal, "_transactions", object()),
                self.assertRaises(TransactionScopeError),
            ):
                acquire_turns(session, request)
            foreign = str(uuid4())
            with (
                patch.object(personal, "_conversation_rows", return_value=({"turn_id": foreign},)),
                patch.object(personal, "_read", wraps=personal._read) as fallback,
                self.assertRaises(ValueError),
            ):
                acquire_turns(session, request)
            self.assertEqual(fallback.call_args.args[0], foreign)

    def test_foreign_principal_does_not_release_private_facts(self):
        request = self.request_facts()
        foreign = replace(request, expected_principal=PrincipalScope(str(uuid4()), str(uuid4())))
        with self.assertRaises(ValueError):
            self.provider.function_tool_currentness_facts(foreign)

    def test_host_joins_detached_private_facts_without_nested_acquisition(self):
        request = self.request_facts()
        facts = self.storage.currentness_facts(request)
        selected = self.outer._selected
        with patch.object(
            type(self.provider),
            "function_tool_currentness_facts",
            side_effect=AssertionError("nested facts acquisition"),
        ):
            self.assertEqual(selected.require_closed_facts(facts, request=request), facts.turn)
            self.outer._require_parent_facts(facts.job, facts.run, facts.delegation)
            self.assertEqual(self.outer._require_turn_claim_rows(facts.turn), request.expected_turn)
        for invalid in (
            replace(facts, private_turn=None),
            replace(facts, conversation_ownership=None),
            replace(facts, grants=()),
            replace(facts, moves=()),
            replace(facts, move_prefix=replace(facts.move_prefix, move_count=2)),
            replace(facts, request=replace(request, acquisition_id=str(uuid4()))),
        ):
            with self.subTest(field=invalid), self.assertRaises(ValueError):
                selected.require_closed_facts(invalid, request=request)

    def test_native_request_cannot_consume_model_facts_or_alias_model_retention(self):
        from branespace.data_layer.agent_custody.currentness.retention import fact_key
        from branespace.kernel.domain.extensions.runtime import MoveState
        from branespace.kernel.ports.tools.currentness import FunctionToolMoveCurrentnessRequest

        request = self.request_facts()
        facts = self.storage.currentness_facts(request)
        native = FunctionToolMoveCurrentnessRequest(
            **{
                name: getattr(request, name)
                for name in (
                    "acquisition_id",
                    "history",
                    "job_id",
                    "run_id",
                    "delegation_id",
                    "expected_profile",
                    "expected_turn",
                    "expected_principal",
                    "grants",
                    "profile_cursor",
                    "profile_dependencies",
                    "runtime_cursor",
                )
            },
            move_id=request.expected_moves[-1].id,
            callback_ordinal=len(request.expected_moves),
            move_type="agent.run.web_search.v1",
            move_states=(MoveState.RUNNING,),
        )
        self.assertNotEqual(fact_key(native), fact_key(request))
        with self.assertRaises(ValueError):
            self.outer._selected.require_closed_facts(facts, request=native)
        with (
            patch.object(
                type(self.provider), "function_tool_currentness_facts", return_value=facts
            ),
            self.assertRaises(RuntimeError),
        ):
            self.storage.currentness_facts(native)
        for values in (
            {"callback_ordinal": True},
            {"move_type": ""},
            {"callback_ordinal": 0},
            {"move_id": None},
            {"move_states": ()},
            {"move_states": (MoveState.COMPLETED, MoveState.COMPLETED)},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(native, **values)
        empty = replace(native, move_id=None, move_type=None, callback_ordinal=0)
        self.assertEqual(empty.prefix_read_limit, 1)
        unexpected = self.storage.currentness_facts(empty)
        self.assertEqual(len(unexpected.moves), 1)
        with self.assertRaisesRegex(ValueError, "prefix_invalid"):
            self.outer._selected.require_closed_facts(unexpected, request=empty)

    def test_currentness_owner_rejects_reentry_and_releases_guard_after_failure(self):
        request = self.request_facts()
        acquire = self.provider.function_tool_currentness_facts

        def recursive(value):
            with self.assertRaises(RuntimeError):
                self.storage.currentness_facts(value)
            raise OSError("fixture native cleanup failed")

        with (
            patch.object(
                type(self.provider), "function_tool_currentness_facts", side_effect=recursive
            ),
            self.assertRaises(OSError),
        ):
            self.storage.currentness_facts(request)

        self.assertEqual(self.storage.currentness_facts(request).request, request)
        foreign = replace(acquire(request), request=replace(request, acquisition_id=str(uuid4())))
        with (
            patch.object(
                type(self.provider), "function_tool_currentness_facts", return_value=foreign
            ),
            self.assertRaises(RuntimeError),
        ):
            self.storage.currentness_facts(request)

    def test_detached_admission_requires_each_current_exact_grant(self):
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
            FunctionToolRuntimeEvidence,
        )
        from branespace.app.services.agents.tools.authority.admission_facts import (
            require_model_release_facts,
        )

        request = self.request_facts()
        selectors = self.admission.model_release_grant_selectors(())
        request = replace(request, grants=selectors)
        evidence = FunctionToolRuntimeEvidence(
            self.profile.agent.generation, self.profile._manifests
        )
        facts = self.storage.currentness_facts(request)
        require_model_release_facts(self.admission, facts, evidence, ())
        for invalid in (
            replace(facts, grants=facts.grants[:-1]),
            replace(facts, grants=(*facts.grants, facts.grants[0])),
            replace(
                facts, grants=(replace(facts.grants[0], event_revision=None), *facts.grants[1:])
            ),
        ):
            with self.subTest(facts=invalid), self.assertRaises(FunctionToolAdmissionError):
                require_model_release_facts(self.admission, invalid, evidence, ())
        self.revoke_model()
        later = self.storage.currentness_facts(request)
        with self.assertRaises(FunctionToolAdmissionError):
            require_model_release_facts(self.admission, later, evidence, ())

    def test_closed_model_boundary_keeps_callbacks_outside_native_custody(self):
        self.arrange()
        invoke = self.bound.invoke_in_move
        observed = []
        computer = self.outer._computer.inspect_fixture_computer_currentness

        def callback(**values):
            self.assertIsNone(self.storage._phase)
            self.assertFalse(self.storage._observing)
            observed.append("computer")
            return computer(**values)

        def probe(**values):
            with self.storage.read("fixture_closed_request") as phase:
                moves = tuple(phase.session.runtime.list_moves_for_run(self.claim.run.id))
                parents = self.moves._parents(phase)
            with patch.object(
                type(self.outer._computer),
                "inspect_fixture_computer_currentness",
                side_effect=callback,
            ):
                self.outer.require_closed_model_currentness(
                    admission=self.admission,
                    moves=moves,
                    parents=parents,
                    model_policy=self.prepared.model_policy,
                    model_round_ordinal=self.moves._calls,
                    sources=(),
                )
            return invoke(**values)

        with patch.object(self.bound, "invoke_in_move", probe):
            self.execute()
        self.assertEqual(observed, ["computer"])
        self.assertEqual(len(self.requests()), 1)

    def test_callback_revocation_invalidates_second_closed_model_observation(self):
        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerUnavailableError,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
        )

        self.arrange()
        observed = []
        computer = self.outer._computer.inspect_fixture_computer_currentness

        def revoke(**values):
            result = computer(**values)
            self.revoke_model()
            observed.append("revoked")
            return result

        def probe(**values):
            with self.storage.read("fixture_closed_request") as phase:
                moves = tuple(phase.session.runtime.list_moves_for_run(self.claim.run.id))
                parents = self.moves._parents(phase)
            with (
                patch.object(
                    type(self.outer._computer),
                    "inspect_fixture_computer_currentness",
                    side_effect=revoke,
                ),
                self.assertRaises(FunctionToolAdmissionError),
            ):
                self.outer.require_closed_model_currentness(
                    admission=self.admission,
                    moves=moves,
                    parents=parents,
                    model_policy=self.prepared.model_policy,
                    model_round_ordinal=self.moves._calls,
                    sources=(),
                )
            observed.append("denied")
            raise FunctionToolAdmissionError("fixture callback authority revoked")

        with (
            patch.object(self.bound, "invoke_in_move", probe),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(observed, ["revoked", "denied"])
        self.assertEqual(self.requests(), [])

    def retaining_facts_provider(self):
        provider = getattr(self.provider, "native", self.provider)
        if self.dialect == "postgresql":
            from branespace.data_layer.postgresql.database.connection import (
                PostgreSQLConnectionOwner,
            )
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            revision = CoreStorageRevision(
                self.history.identity,
                1,
                "a" * 64,
                self.history.identity.bootstrap_digest,
            )
            owner = PostgreSQLConnectionOwner(
                provider.destination,
                expected_revision=revision,
                expected_history=self.history,
            )
            self.addCleanup(owner.close)
            provider = replace(provider, expected_revision=revision, connection_owner=owner)
        elif self.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            owner = MySQLRuntimeConnections(
                provider.destination,
                expected_revision=provider.expected_revision,
            )
            self.addCleanup(owner.close)
            provider = replace(provider, resources=owner)
        provider = replace(provider, expected_history=self.history)
        if hasattr(self.provider, "native"):
            return replace(self.provider, native=provider)
        return provider

    def test_retained_facts_probe_fresh_clock_detach_and_reject_projection_only_deletion(self):
        from branespace.data_layer.agent_custody.currentness import read
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        request = self.request_facts()
        provider = self.retaining_facts_provider()
        first = provider.function_tool_currentness_facts(request)
        fresh_request = replace(request, acquisition_id=str(uuid4()))
        original_job = first.job.payload.copy()
        object.__setattr__(first.job, "payload", dict(original_job, consumer_mutation=True))
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            patch.object(read, "acquire_grants", side_effect=AssertionError("repeated payload")),
            meter.enabled(),
        ):
            # The first fixed-profile borrower may need native connection
            # initialization. Record it separately from steady-state reuse.
            with meter.measure("first_fixed_probe"):
                provider.function_tool_currentness_facts(fresh_request)
            with meter.measure("warm_facts"):
                warm = provider.function_tool_currentness_facts(fresh_request)
        self.assertEqual(warm.request, fresh_request)
        self.assertEqual(warm.job.payload, original_job)
        self.assertEqual(warm.moves, request.expected_moves)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertGreater(report["windows"]["warm_facts"]["product"]["execute"], 0)
        if self.dialect in ("sqlite", "postgresql"):
            # The head comparison shares BEGIN/ROLLBACK with any payload miss.
            self.assertEqual(report["windows"]["warm_facts"]["product"]["execute"], 3)
        # A different selected owner changes the private projection without an
        # event. The committed clock must force its original canonical reader.
        with self.reopen().session() as writer, writer.transaction():
            before = writer.events.head_sequence()
            OwnershipObservationContract.delete_projection(
                self,
                writer,
                request.expected_turn.conversation_id,
            )
            self.assertEqual(writer.events.head_sequence(), before)
        with (
            # Missing ownership now rejects the joined graph before grant
            # payloads are read; prove that a fresh cold snapshot was opened.
            patch.object(
                read,
                "retained_currentness_acquisition",
                wraps=read.retained_currentness_acquisition,
            ) as cold,
            self.assertRaises(ValueError),
        ):
            provider.function_tool_currentness_facts(request)
        self.assertEqual(cold.call_count, 1)

    def test_retained_facts_key_binds_complete_selectors_and_failed_probe_discards(self):
        from branespace.data_layer.agent_custody.currentness import read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        request = self.request_facts()
        provider = self.retaining_facts_provider()
        provider.function_tool_currentness_facts(request)
        changed = replace(request, grants=())
        with patch.object(read, "acquire_grants", wraps=read.acquire_grants) as payload:
            self.assertEqual(provider.function_tool_currentness_facts(changed).grants, ())
            self.assertEqual(payload.call_count, 1)
        with (
            patch.object(
                read,
                "retained_currentness_acquisition",
                side_effect=TransactionScopeError("cleanup failed"),
            ),
            self.assertRaisesRegex(TransactionScopeError, "cleanup failed"),
        ):
            provider.function_tool_currentness_facts(request)
        with patch.object(read, "acquire_grants", wraps=read.acquire_grants) as payload:
            provider.function_tool_currentness_facts(request)
            self.assertEqual(payload.call_count, 1)

    def test_retained_facts_cover_only_their_exact_returned_profile_head(self):
        from branespace.data_layer.agent_custody.currentness import read
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChanges,
        )

        request = self.request_facts()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.currentness.advance",
                actor_id=None,
                source="fixture.currentness",
                payload={},
            )
        provider = self.retaining_facts_provider()
        first = provider.function_tool_currentness_facts(request)
        head = first.profile_changes.cursor
        self.assertNotEqual(head, request.profile_cursor)
        advanced = replace(request, acquisition_id=str(uuid4()), profile_cursor=head)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            patch.object(read, "acquire_grants", side_effect=AssertionError("duplicate facts")),
            meter.enabled(),
        ):
            # A first private probe may initialize its transport; steady reuse
            # still performs its own fresh complete committed-clock observation.
            with meter.measure("first_returned_head"):
                provider.function_tool_currentness_facts(advanced)
            with meter.measure("same_returned_head"):
                observed = provider.function_tool_currentness_facts(advanced)
        self.assertEqual(observed.request, advanced)
        self.assertEqual(
            observed.profile_changes,
            ProfilePreparationChanges(
                head,
                frozenset(),
                False,
                None,
            ),
        )
        self.assertEqual(
            replace(observed, request=first.request, profile_changes=first.profile_changes), first
        )
        report = meter.report()
        self.assertTrue(report["valid"])
        if self.dialect in ("sqlite", "postgresql"):
            self.assertEqual(report["windows"]["same_returned_head"]["product"]["execute"], 3)
        for wrong in (
            replace(head, sequence=head.sequence + 1),
            replace(head, event_id=str(uuid4())),
        ):
            with (
                self.subTest(cursor=wrong),
                patch.object(
                    read,
                    "acquire_grants",
                    wraps=read.acquire_grants,
                ) as payload,
            ):
                rejected = provider.function_tool_currentness_facts(
                    replace(
                        advanced,
                        acquisition_id=str(uuid4()),
                        profile_cursor=wrong,
                    )
                )
                self.assertEqual(payload.call_count, 1)
                self.assertTrue(rejected.profile_changes.invalidate_all)

    def test_returned_head_reuse_reloads_after_independent_grant_revocation(self):
        from branespace.data_layer.agent_custody.currentness import read

        request = self.request_facts()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.currentness.advance",
                actor_id=None,
                source="fixture.currentness",
                payload={},
            )
        provider = self.retaining_facts_provider()
        first = provider.function_tool_currentness_facts(request)
        advanced = replace(
            request, acquisition_id=str(uuid4()), profile_cursor=first.profile_changes.cursor
        )
        with patch.object(read, "acquire_grants", side_effect=AssertionError("duplicate facts")):
            self.assertEqual(
                provider.function_tool_currentness_facts(advanced).grants, first.grants
            )
        self.revoke_model()
        with patch.object(read, "acquire_grants", wraps=read.acquire_grants) as payload:
            revoked = provider.function_tool_currentness_facts(advanced)
        self.assertEqual(payload.call_count, 1)
        self.assertEqual(first.grants[0].record.status.value, "active")
        self.assertEqual(revoked.grants[0].record.status.value, "revoked")
        self.assertGreater(revoked.grants[0].event_revision, first.grants[0].event_revision)

    def test_steering_inventory_is_retained_raw_and_observes_projection_only_deletion(self):
        from importlib import import_module

        from branespace.data_layer.agent_custody.currentness import read
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict

        request = self.request_facts()
        provider = self.retaining_facts_provider()
        self.assertIsNone(provider.function_tool_currentness_facts(request).steering_inputs)
        request = replace(request, read_steering_inputs=True)
        self.assertEqual(provider.function_tool_currentness_facts(request).steering_inputs, ())
        with patch.object(
            read, "acquire_steering_inputs", side_effect=AssertionError("payload reread")
        ):
            self.assertEqual(provider.function_tool_currentness_facts(request).steering_inputs, ())
        # A second selected owner creates a real canonical input. A new clock
        # forces the original complete inventory; the prior empty result grants
        # neither permission to ignore the input nor a retained allow decision.
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )

        inputs = PendingInputs(self.home, execution=PersonalExecutionStorage(self.reopen()))
        self.addCleanup(inputs.close)
        item = inputs.enqueue(
            session_id=self.turn.conversation_id,
            input_id=str(uuid4()),
            mode="steer",
            target_turn_id=self.turn.turn_id,
            command={"family": "steer", "submission": {"text": "fixture steering"}},
        )
        facts = provider.function_tool_currentness_facts(request)
        self.assertEqual(facts.steering_inputs, (item,))
        object.__setattr__(facts.steering_inputs[0], "state", "removed")
        self.assertEqual(provider.function_tool_currentness_facts(request).steering_inputs, (item,))
        with self.reopen().session() as writer, writer.transaction():
            before = writer.events.head_sequence()
            table = (
                "[__core__].[conversation_pending_inputs]"
                if self.dialect == "sqlserver"
                else "conversation_pending_inputs"
            )
            bind = ":input_id" if self.dialect in ("sqlite", "oracle") else "%(input_id)s"
            sql, values = f"DELETE FROM {table} WHERE input_id={bind}", {"input_id": item.input_id}
            if self.dialect in ("sqlite", "postgresql"):
                writer._connection.execute(sql, values).close()
            else:
                module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                module.execute(writer._connection, sql, values)
            self.assertEqual(writer.events.head_sequence(), before)
        with self.assertRaises(PendingInputConflict):
            provider.function_tool_currentness_facts(request)

    def test_steering_inventory_preserves_unrelated_input_and_run_join_validation(self):
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            INPUT_EVENT,
            PendingInputConflict,
        )

        request = replace(self.request_facts(), read_steering_inputs=True)
        provider = self.retaining_facts_provider()
        self.assertEqual(provider.function_tool_currentness_facts(request).steering_inputs, ())
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=INPUT_EVENT,
                source="fixture.malformed",
                actor_id=None,
                payload={
                    "input_id": str(uuid4()),
                    "session_id": self.turn.conversation_id,
                    "mode": "queue",
                    "target_turn_id": None,
                },
            )
        # A target-only absence probe would incorrectly skip this corruption.
        with self.assertRaises(PendingInputConflict):
            provider.function_tool_currentness_facts(request)
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type="kernel.conversation.turn.fixture_contradiction",
                source="fixture.malformed",
                actor_id=None,
                payload={"run_id": request.run_id, "turn_id": str(uuid4())},
            )
        # The pending-input Run join is deliberately broader than the known
        # function-tool lifecycle event set; it must still reject ambiguity.
        with self.assertRaisesRegex(PendingInputConflict, "conflicting personal turns"):
            provider.function_tool_currentness_facts(request)

    def test_unconfirmed_cold_cleanup_never_returns_or_publishes_retained_facts(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        from branespace.data_layer.agent_custody.currentness import read, retention
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        request = self.request_facts()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.currentness.advance",
                actor_id=None,
                source="fixture.currentness",
                payload={},
            )
        provider = self.retaining_facts_provider()
        native = getattr(provider, "native", provider)
        boundary = (
            "_resource_read_phase" if self.dialect in ("sqlite", "postgresql") else "phase_session"
        )
        original = getattr(type(native), boundary)
        remembered, remember = [], read.remember

        def observed_remember(session, selected, facts, clock, **options):
            remembered.append(facts.profile_changes.cursor)
            return remember(session, selected, facts, clock, **options)

        @contextmanager
        def unconfirmed(instance, **options):
            with original(instance, **options) as owner:
                # Simulate a native cleanup owner that could not acknowledge
                # release. The existing publication decorator reads this receipt.
                owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                yield owner

        with (
            patch.object(type(native), boundary, unconfirmed),
            patch.object(read, "remember", observed_remember),
            self.assertRaisesRegex(TransactionScopeError, "cleanup is unconfirmed"),
        ):
            provider.function_tool_currentness_facts(request)
        self.assertEqual(len(remembered), 1)
        self.assertNotEqual(remembered[0], request.profile_cursor)
        for selected in (request, replace(request, profile_cursor=remembered[0])):
            self.assertIsNone(retention.known_facts(native, selected, dialect=self.dialect))
        with patch.object(read, "acquire_grants", wraps=read.acquire_grants) as payload:
            provider.function_tool_currentness_facts(request)
            self.assertEqual(payload.call_count, 1)

    def test_retained_clock_regression_or_contradictory_event_head_denies_and_discards(self):
        from branespace.data_layer.agent_custody.currentness import read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        request = self.request_facts()
        provider = self.retaining_facts_provider()
        current = read.current_facts
        for defect in ("clock", "head"):
            with self.subTest(defect=defect):
                provider.function_tool_currentness_facts(request)

                def contradict(known, request, observed, namespace, clock, _defect=defect):
                    if _defect == "clock":
                        clock = (
                            clock - 1
                            if type(clock) is int
                            else (clock[0], clock[1] - 1, *clock[2:])
                        )
                    else:
                        observed = replace(
                            observed,
                            cursor=replace(
                                observed.cursor,
                                event_id=str(uuid4()),
                            ),
                        )
                    return current(known, request, observed, namespace, clock)

                with (
                    patch.object(read, "current_facts", side_effect=contradict),
                    self.assertRaises(TransactionScopeError),
                ):
                    provider.function_tool_currentness_facts(request)
                with patch.object(read, "acquire_grants", wraps=read.acquire_grants) as payload:
                    provider.function_tool_currentness_facts(request)
                    self.assertEqual(payload.call_count, 1)

    def invocation_request(self):
        from branespace.kernel.ports.tools.currentness import (
            FunctionToolInvocationCurrentnessRequest,
        )

        turn = self.outer._turn
        return FunctionToolInvocationCurrentnessRequest(
            self.history,
            self.claim.job.id,
            self.claim.run.id,
            self.claim.delegation.delegation_id,
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        )

    def test_memory_grants_share_the_invocation_read_only_at_the_same_cut(self):
        from branespace.data_layer.agent_custody.memory_currentness.read import (
            invocation_pair_parts,
        )
        from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

        request = self.request_facts()
        invocation = self.invocation_request()
        pair = RuntimeAuthorityRequest(
            self.history, (request.runtime_cursor,), (), (request.grants[0],)
        )
        with self.storage.read("read_memory_alone") as visit:
            expected = visit.session.memory_pair_authority_facts(pair)
        self.assertIsNot(expected, NotImplemented)
        with self.storage.read("read_turn_and_memory") as visit:
            session, phase = visit.session, visit.session.transactions._storage_phase
            facts = session.read_function_tool_invocation_currentness(
                replace(invocation, memory_authority=pair), scope=None
            )
            self.assertEqual(facts.private_turn.turn_id, invocation.turn_id)
            self.assertEqual(phase._invocation_memory_pair[0], pair)
            self.assertEqual(session.memory_pair_authority_facts(pair), expected)
            self.assertIsNone(phase._invocation_memory_pair)
        with self.storage.read("unretained_turn_and_memory") as visit:
            session = visit.session
            for unknown in (object(), False):
                with patch.object(session, "_fact_components", unknown, create=True):
                    self.assertEqual(
                        invocation_pair_parts(session, pair, dialect=self.dialect), ((), None)
                    )
            with patch.object(session, "_fact_components", None, create=True):
                session.read_function_tool_invocation_currentness(
                    replace(invocation, memory_authority=pair), scope=None
                )
                self.assertEqual(session.memory_pair_authority_facts(pair), expected)
        self.revoke_model()
        with self.storage.read("next_memory_boundary") as visit:
            self.assertIsNone(
                getattr(visit.session.transactions._storage_phase, "_invocation_memory_pair", None)
            )
        after = self.provider.memory_pair_authority_facts(pair)
        self.assertEqual(after.scoped_grants[0].record.status.value, "revoked")
        self.assertGreater(
            after.scoped_grants[0].event_revision, expected.scoped_grants[0].event_revision
        )

    def test_invocation_acquisition_rejects_callback_write_and_foreign_turn(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import TransactionError

        self.arrange()
        request = self.invocation_request()
        with self.storage.read("fixture_before") as phase:
            before = phase.session.events.head_sequence()
        with self.assertRaises(TransactionError), self.storage.write("fixture_mutation") as phase:
            session = phase.session
            original = session.function_tool_turns.for_run

            def write_during_read(**selectors):
                result = original(**selectors)
                session.events.append_in_current_transaction(
                    scope=phase.scope,
                    event_type="fixture.unowned_read_write",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                return result

            with patch.object(session.function_tool_turns, "for_run", write_during_read):
                session.read_function_tool_invocation_currentness(request, scope=phase.scope)
        with self.storage.read("fixture_after") as phase:
            self.assertEqual(phase.session.events.head_sequence(), before)
        with self.storage.write("fixture_foreign") as phase, self.assertRaises(TransactionError):
            phase.session.read_function_tool_invocation_currentness(
                replace(request, turn_id=str(uuid4())), scope=phase.scope
            )
        # A complete graph cannot escape after its native writer has ended.
        from importlib import import_module

        with (
            self.assertRaises((TransactionError, ConversationStorageError)),
            self.storage.write("fixture_native_end") as phase,
        ):
            session = phase.session
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            acquire = adapter.acquire

            def end_native_writer(*args, **kwargs):
                facts = acquire(*args, **kwargs)
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute("COMMIT").close()
                else:
                    import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    ).execute(
                        session._connection,
                        "COMMIT",
                    )
                return facts

            with patch.object(adapter, "acquire", end_native_writer):
                session.read_function_tool_invocation_currentness(request, scope=phase.scope)
        if self.dialect == "sqlite":
            # The native authorizer denies an unowned COMMIT at dispatch; the
            # public provider wraps that denial. The owner still proves abort.
            phase.require_rolled_back()
            with self.storage.read("fixture_native_end_rolled_back") as phase:
                self.assertEqual(phase.session.events.head_sequence(), before)

    def test_invocation_graph_is_one_fresh_statement_with_original_facts(self):
        from importlib import import_module

        from branespace.data_layer.agent_custody.currentness.invocation_graph import (
            InvocationGraphFacts,
            acquire_private_invocation,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.arrange()
        request = self.invocation_request()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.storage.write("fixture_invocation_graph") as phase:
            session = phase.session
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            expected = session.function_tool_turns.for_run(
                job_id=request.job_id, run_id=request.run_id
            )
            identity = session.local_identity.read()
            ownership = session.ownership.get_owned(
                request.conversation_id,
                PrincipalScope(identity.principal_id, identity.private_space_id),
            )
            with meter.enabled(), meter.measure("invocation_graph"):
                first = adapter.acquire(session, request, scope=phase.scope)
                second = adapter.acquire(session, request, scope=phase.scope)
                private, owned = acquire_private_invocation(session, second, request)
            self.assertIsInstance(first, InvocationGraphFacts)
            self.assertEqual(first.turn, expected)
            self.assertEqual(first.identity, identity)
            self.assertEqual((first.ownership, owned), (ownership, ownership))
            self.assertEqual(private, expected.turn)
            self.assertEqual(first, second)
            self.assertIsNot(first, second)
            self.assertIsNot(first.turn, second.turn)
            # Nested native substitutions keep their original path too; a
            # custom turn decoder must never silently disappear from dispatch.
            method = "get" if self.dialect == "sqlite" else "_accepted_history"
            with patch.object(session.turns, method, wraps=getattr(session.turns, method)):
                self.assertIs(adapter.acquire(session, request, scope=phase.scope), NotImplemented)
            for reader, method in (
                (session.ownership, "get_owned"),
                (session.ownership, "_require_ownership_records"),
                (session.personal_turns, "_conversation_rows"),
            ):
                with patch.object(reader, method, wraps=getattr(reader, method)) as substitute:
                    self.assertIs(
                        adapter.acquire(session, request, scope=phase.scope), NotImplemented
                    )
                    session.read_function_tool_invocation_currentness(request, scope=phase.scope)
                    self.assertTrue(substitute.called)
            for participant in (
                session.personal_turns,
                session.local_identity,
                session.history,
                session.ownership,
            ):
                with (
                    patch.object(participant, "_transactions", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    adapter.acquire(session, request, scope=phase.scope)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["invocation_graph"]["product"]["execute"], 2)

    def test_invocation_private_graph_rejects_ownership_tampering(self):
        from importlib import import_module

        from branespace.data_layer.agent_custody.currentness.invocation_graph import (
            acquire_private_invocation,
        )
        from branespace.kernel.domain.governance.identity import ResourceAuthorityError

        self.arrange()
        request = self.invocation_request()
        with self.storage.read("fixture_owner") as phase:
            identity = phase.session.local_identity.read()
            ownership = phase.session.ownership.get_owned(
                request.conversation_id,
                PrincipalScope(identity.principal_id, identity.private_space_id),
            )
            other_relation = (
                phase.session.function_tool_turns.for_run(
                    job_id=request.job_id,
                    run_id=request.run_id,
                )
                .relations[0]
                .id
            )
        bind = ":id" if self.dialect in ("sqlite", "oracle") else "%(id)s"
        other = ":other" if self.dialect in ("sqlite", "oracle") else "%(other)s"
        cases = (
            (
                "resource_ownerships",
                "DELETE FROM {table} WHERE resource_id=",
                request.conversation_id,
            ),
            (
                "resource_ownerships",
                "UPDATE {table} SET ownership_relation_id=" + other + " WHERE resource_id=",
                request.conversation_id,
            ),
            (
                "branes",
                "UPDATE {table} SET brane_type='fixture.tampered' WHERE id=",
                request.conversation_id,
            ),
            (
                "relations",
                "UPDATE {table} SET weight=0.5 WHERE id=",
                ownership.ownership_relation_id,
            ),
            (
                "relation_participants",
                "DELETE FROM {table} WHERE relation_id=",
                ownership.ownership_relation_id,
            ),
        )
        for table, query, identity in cases:
            with (
                self.subTest(query=query),
                self.assertRaisesRegex(RuntimeError, "discard ownership fixture"),
                self.storage.write("fixture_owner_corruption") as phase,
            ):
                session = phase.session
                table = f"[__core__].[{table}]" if self.dialect == "sqlserver" else table
                sql = query.format(table=table) + bind
                parameters = {"id": identity}
                if other in query:
                    parameters["other"] = other_relation
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute(sql, parameters).close()
                else:
                    import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    ).execute(
                        session._connection,
                        sql,
                        parameters,
                    )
                adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
                with self.assertRaises((ValueError, ResourceAuthorityError)):
                    facts = adapter.acquire(session, request, scope=phase.scope)
                    self.assertIsNot(facts, NotImplemented)
                    acquire_private_invocation(session, facts, request)
                raise RuntimeError("discard ownership fixture")
        with self.storage.write("fixture_owner_restored") as phase:
            self.assertEqual(
                phase.session.read_function_tool_invocation_currentness(
                    request,
                    scope=phase.scope,
                ).conversation_ownership,
                ownership,
            )

    def test_invocation_private_graph_rejects_exclusion_without_history_transition(self):
        from importlib import import_module

        from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange()
        request = self.invocation_request()
        with (
            self.assertRaisesRegex(RuntimeError, "discard exclusion fixture"),
            self.storage.write("fixture_orphan_exclusion") as phase,
        ):
            session = phase.session
            session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type=RESTORED_DELETION_EVENT,
                source="kernel.storage",
                actor_id="local.node.operator",
                payload={},
            )
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            with self.assertRaises(CoreStorageUnavailable):
                adapter.acquire(session, request, scope=phase.scope)
            raise RuntimeError("discard exclusion fixture")
        with self.storage.write("fixture_exclusion_rolled_back") as phase:
            self.assertIsNotNone(
                phase.session.read_function_tool_invocation_currentness(
                    request,
                    scope=phase.scope,
                ).private_turn
            )

    def test_invocation_graph_rejects_conflicting_canonical_run_identity(self):
        from importlib import import_module

        from branespace.kernel.ports.substrate.transactions import TransactionError

        self.arrange()
        request = self.invocation_request()
        with self.storage.read("fixture_graph_before") as phase:
            turn = phase.session.function_tool_turns.for_run(
                job_id=request.job_id, run_id=request.run_id
            )
            binding = next(
                event
                for event in turn.lifecycle
                if event.event_type == "kernel.conversation.turn.agent_run_bound"
            )
            before = phase.session.events.head_sequence()
        with (
            self.assertRaises((ValueError, TransactionError)),
            self.storage.write("fixture_graph_conflict") as phase,
        ):
            session = phase.session
            session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type=binding.event_type,
                source=binding.source,
                actor_id=binding.actor_id,
                payload=dict(binding.payload, turn_id=str(uuid4())),
            )
            # Exercise the actual joined selector, including canonical events
            # that disagree with the requested and projected turn identity.
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            result = adapter.acquire(session, request, scope=phase.scope)
            self.assertIsNot(result, NotImplemented)
            self.fail("conflicting canonical Run identity was accepted")
        with self.storage.read("fixture_graph_after") as phase:
            self.assertEqual(phase.session.events.head_sequence(), before)


class SQLiteCurrentnessFactsTests(CurrentnessFactsContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCurrentnessFactsTests(CurrentnessFactsContract, unittest.TestCase):
    dialect = "postgresql"

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_cold_clock_and_turn_creation_can_be_read_together(self):
        from branespace.data_layer.agent_custody.turns.graph import (
            MAXIMUM_GRAPH_ROWS,
            decode_turn_graph,
            turn_graph_parts,
        )
        from branespace.data_layer.postgresql.transactions.change_tracking import (
            decode_revision,
            revision_query_parts,
        )
        from branespace.data_layer.transactions.query_parts import statement

        turn_id = self.request_facts().expected_turn.turn_id
        parts = (turn_graph_parts(dialect=self.dialect, turn_id=turn_id), revision_query_parts())
        sql, params = statement(
            parts,
            dialect=self.dialect,
            maximum_rows=MAXIMUM_GRAPH_ROWS + 1,
            independent_owners=True,
        )
        with (
            self.storage.read("fixture_turn_and_clock") as phase,
            phase.session._connection.execute(sql, params) as cursor,
        ):
            rows = cursor.fetchall()
        clock_rows = [row for row in rows if row["record_role"] == "committed_change"]
        self.assertGreaterEqual(decode_revision(clock_rows), 0)
        graph = decode_turn_graph(rows, dialect=self.dialect)
        self.assertEqual(graph.brane.id, turn_id)
        self.assertEqual(graph.brane_event.id, graph.brane.source_event_id)


class _NativeFactsFixture:
    def setUp(self):
        self.setup_worker(type(self).setup_selected_fixture)

    def setup_selected_fixture(self):
        from tests.integration.agents.function_tool_preparation.storage.fixture import arrange

        self.native_facts = self.fixture_type()
        self.addCleanup(self.native_facts.doCleanups)
        self.native_facts.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = self.reopen()
        arrange(self)

    def reopen(self):
        return self.native_facts.provider()


class MySQLCurrentnessFactsTests(
    _NativeFactsFixture, CurrentnessFactsContract, MySQLRestoreFixture
):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleCurrentnessFactsTests(
    _NativeFactsFixture, CurrentnessFactsContract, OracleRestoreFixture
):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture

    def test_model_release_observes_revocation_with_separate_native_reads(self):
        from branespace.data_layer.agent_custody.currentness import read

        request = self.request_facts()
        with patch.object(
            read, "_closed_model_facts", side_effect=AssertionError("combined Oracle query")
        ):
            first = self.provider.function_tool_currentness_facts(request)
            self.revoke_model()
            current = self.provider.function_tool_currentness_facts(request)
        self.assertEqual(first.grants[0].record.status.value, "active")
        self.assertEqual(current.grants[0].record.status.value, "revoked")
        self.assertGreater(current.grants[0].event_revision, first.grants[0].event_revision)
        self.assertEqual((current.job, current.run), (first.job, first.run))


class SQLServerCurrentnessFactsTests(
    _NativeFactsFixture,
    CurrentnessFactsContract,
    SQLServerRestoreFixture,
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture
