"""Retained currentness facts across changed grants, steering and transaction cleanup."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class RetainedCurrentnessChecks:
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
        from branespace.data_layer.common.agent_custody.currentness import read
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        request = self.request_facts()
        provider = self.retaining_facts_provider()
        first = provider.function_tool_currentness_facts(request)
        fresh_request = replace(request, acquisition_id=str(uuid4()))
        original_job = first.job.payload.copy()
        object.__setattr__(first.job, "payload", dict(original_job, consumer_mutation=True))
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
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
        from branespace.data_layer.common.agent_custody.currentness import read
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
        from branespace.data_layer.common.agent_custody.currentness import read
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
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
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
        from branespace.data_layer.common.agent_custody.currentness import read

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

        from branespace.data_layer.common.agent_custody.currentness import read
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

        from branespace.data_layer.common.agent_custody.currentness import read, retention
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
        from branespace.data_layer.common.agent_custody.currentness import read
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
