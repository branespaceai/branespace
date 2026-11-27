"""Queue prompt observations across admission, history and command writes."""

import json
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
    personal_turn_session,
)
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from tests.support.agents.inputs.reads import (
    assert_owned_queue_stage_acquires_input_graph_once_until_write,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class QueuePromptDomainChecks:
    def observations(self):
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result

    def test_owned_queue_stage_acquires_input_graph_once_until_write(self):
        assert_owned_queue_stage_acquires_input_graph_once_until_write(self)

    def test_owned_queue_route_uses_one_graph_and_keeps_replacement_reader(self):
        from branespace.data_layer.common.agent_custody.inputs import routing_reads
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt

        conversation = self.conversation()
        route = RoutingAttempt(
            str(uuid4()),
            conversation,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "c" * 64,
            "sha256:" + "d" * 64,
            "e" * 64,
        )
        with self.transaction() as (session, _, scope):
            session.routing_attempts.reserve(route, scope=scope)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            with patch.object(routing_reads, "_read", wraps=routing_reads._read) as graphs:
                self.assertEqual(store.route_by_request(route.request_key_digest), route)
                self.assertEqual(store.active_route(conversation), route)
                self.assertEqual(store._routing(route.attempt_id)[0], route)
                self.assertEqual(graphs.call_count, 1)
                with (
                    patch.object(store._relations, "get_relation", return_value=None) as replaced,
                    self.assertRaises(PendingInputConflict),
                ):
                    store._routing(route.attempt_id)
                replaced.assert_called()

    def test_owned_queue_graph_refuses_mutation_before_next_read(self):
        import subprocess
        import sys

        from branespace.data_layer.sqlite.database.manager import database_path
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with self.assertRaises(TransactionScopeError), personal_turn_session(execution) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            self.assertEqual(store.get(record.input_id), record)
            current.session._connection.execute(
                "UPDATE conversation_pending_inputs SET position=2 WHERE input_id=?",
                (record.input_id,),
            )
            with self.assertRaises(PendingInputConflict):
                store.get(record.input_id)
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sqlite3,sys; "
                "db=sqlite3.connect(sys.argv[1]); "
                "db.execute('UPDATE conversation_pending_inputs SET position=3 WHERE input_id=?', "
                "(sys.argv[2],)); db.commit(); db.close()",
                str(database_path(self.home)),
                record.input_id,
            ],
            check=True,
            capture_output=True,
            timeout=10,
        )
        with (
            self.assertRaises(PendingInputConflict),
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
        ):
            store.get(record.input_id)

    def test_closed_queue_inventory_uses_one_admitted_history(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from tests.support.agents.performance.timer import StageTimer

        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
            store.advance(record, state="removed")
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        timer = StageTimer()
        timer.watch(SQLiteHistoryReader.fact_history, kind="count", label="history_interval")
        with (
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
            timer,
        ):
            self.assertEqual(store.sessions(), ())
            self.assertEqual(store.list(record.session_id), ())
        self.assertFalse(
            any(row["boundary"] == "history_interval" for row in timer.snapshot()["calls"])
        )
        with (
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
            patch.object(
                current.session.history, "fact_history", side_effect=ValueError("substituted")
            ),
            self.assertRaisesRegex(ValueError, "substituted"),
        ):
            store.list(record.session_id)

    def test_recovery_audits_readonly_then_rechecks_actual_changes_in_writer(self):
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        inputs = PendingInputs(self.home, execution=execution)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual(
            [call.kwargs for call in visits.call_args_list],
            [{"readonly": True, "wait_for_locks": True}],
        )
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual([call.kwargs["readonly"] for call in visits.call_args_list], [True, False])
        with inputs.transaction(readonly=True) as store:
            self.assertTrue(store.control(record.session_id)["paused"])
            self.assertEqual(store.get(record.input_id), record)

    def assert_preserved(self, action):
        before = self.observations()
        action()
        after = self.observations()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])

    def test_queue_control_retains_unrelated_domains(self):
        conversation = self.conversation()

        def pause():
            with self.transaction() as (_, store, __):
                store.set_control(conversation, expected_revision=0, paused=True)

        self.assert_preserved(pause)

    def test_private_entry_answers_only_its_conversation_at_the_original_cut(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        selected, other = self.conversation(), self.conversation()
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            first = current.session.conversations.get_private_session(
                selected, current.principal_scope
            )
        self.assertIsNotNone(first)
        calls = PortableDriverCalls(root=REPOSITORY_ROOT)
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(selected)
        ) as current:
            store, principal = current.session.conversations, current.principal_scope
            with calls.enabled(), calls.measure("selected"):
                self.assertEqual(store.get_private_session(selected, principal), first)
            with calls.enabled(), calls.measure("other"):
                self.assertEqual(store.get_private_session(other, principal).conversation_id, other)
            current.session.events.append_in_current_transaction(
                scope=current.scope,
                event_type="scope.changed",
                source="test",
                actor_id=None,
                payload={},
            )
            with calls.enabled(), calls.measure("later"):
                self.assertEqual(store.get_private_session(selected, principal), first)
        reads = [row for row in calls.calls if row["method"] == "execute"]
        self.assertEqual({row["window"] for row in reads}, {"other", "later"})

    def test_queue_admission_uses_complete_rows_once_then_rechecks_after_mutation(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        record = self.record()
        with self.transaction() as (_, store, _scope):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(record.session_id, queue="inventory")
        ) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            with meter.enabled(), meter.measure("entry"):
                self.assertEqual(tuple(store.list(record.session_id)), (record,))
            store.advance(record, state="removed")
            with meter.enabled(), meter.measure("later"):
                self.assertEqual(tuple(store.list(record.session_id)), ())
        pages = [
            call["window"]
            for call in meter.calls
            if call["method"] == "execute"
            and any(
                "/inputs/personal_reads.py:" in site and site.endswith(":_rows")
                for site in call["sites"]
            )
        ]
        self.assertEqual(pages, ["later"])

    def test_preparation_reads_exact_input_and_fresh_cancellation_in_each_stage(self):
        from threading import Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
            PreparationObservations,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        record = self.record()
        with self.transaction() as (_, store, _scope):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        check = PendingInputCancellation(
            record.session_id, None, "pending-input-" + record.input_id, Event()
        )
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with PreparationObservations(
            provider=self.storage,
            history=self.storage.expected_history,
            require_local=lambda: None,
            read_cancellation=check,
        ) as observations:
            with meter.enabled(), meter.measure("stage"), observations.stage():
                pass
            with self.transaction() as (_, store, _scope):
                store.advance(record, state="removed")
            with (
                self.assertRaisesRegex(ValueError, "preparation_input_unavailable"),
                observations.stage(),
            ):
                self.fail("a removed queued input cannot continue preparation")
        for call in meter.calls:
            if call["method"] == "execute":
                self.assertFalse(
                    any(
                        site.endswith((":_get_owned", ":_rows"))
                        and (
                            "/identity/ownership.py:" in site
                            or "/inputs/personal_reads.py:" in site
                        )
                        for site in call["sites"]
                    )
                )

    def test_routed_preparation_reads_the_selected_route_and_observes_cancellation(self):
        from threading import Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
            PreparationObservations,
        )
        from branespace.data_layer.common.agent_custody.inputs import routing_reads
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt

        record = self.record()
        route = RoutingAttempt(
            str(uuid4()),
            record.session_id,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "c" * 64,
            "sha256:" + "d" * 64,
            "e" * 64,
        )
        with self.transaction() as (session, store, scope):
            store.put(record, content=self.input_content)
            session.routing_attempts.reserve(route, scope=scope)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        check = PendingInputCancellation(
            record.session_id, route.attempt_id, "pending-input-" + record.input_id, Event()
        )
        with PreparationObservations(
            provider=self.storage,
            history=self.storage.expected_history,
            require_local=lambda: None,
            read_cancellation=check,
        ) as observations:
            with (
                patch.object(routing_reads, "_read", wraps=routing_reads._read) as ordinary,
                observations.stage(),
            ):
                ordinary.assert_not_called()
            with self.transaction() as (session, _, scope):
                session.routing_attempts.advance(route, state="cancelled", scope=scope)
            with (
                self.assertRaisesRegex(ValueError, "preparation_route_unavailable"),
                observations.stage(),
            ):
                self.fail("a cancelled route cannot continue preparation")

    def test_large_queue_admission_keeps_the_entire_stream(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        conversation = self.conversation()
        records = [self.record(conversation) for _ in range(10)]
        with self.transaction() as (_, store, _scope):
            for record in records[:-1]:
                store.put(record, content=self.input_content)
                store.advance(record, state="removed")
            store.put(records[-1], content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(conversation, current.principal_scope)
        with (
            personal_turn_session(
                execution,
                readonly=True,
                private_read=PersonalConversationRead(conversation, queue="inventory"),
            ) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
        ):
            self.assertEqual(tuple(store.list(conversation)), (records[-1],))

    def test_admitted_model_preset_reads_only_its_selector_until_the_first_write(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        conversation = self.conversation()
        selected, other = ("preset_" + value * 32 for value in ("a", "b"))
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(conversation, current.principal_scope)
        calls = PortableDriverCalls(root=REPOSITORY_ROOT)
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(conversation, model_preset_id=selected)
        ) as current:
            presets = current.session.presets
            with calls.enabled(), calls.measure("selected"):
                self.assertIsNone(presets.get(selected))
                self.assertEqual(presets.get_with_latest_event(selected), (None, None))
            with calls.enabled(), calls.measure("other"):
                self.assertIsNone(presets.get(other))
            current.session.events.append_in_current_transaction(
                scope=current.scope,
                event_type="scope.changed",
                source="test",
                actor_id=None,
                payload={},
            )
            with calls.enabled(), calls.measure("after write"):
                self.assertEqual(presets.get_with_latest_event(selected), (None, None))
        self.assertEqual(
            [row["window"] for row in calls.calls if row["method"] == "execute"],
            ["other", "after write"],
        )

    def test_command_receipts_preserve_existing_owner_reads_in_the_same_writer(self):
        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            read_private_session,
        )
        from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
        from tests.support.agents.performance.timer import StageTimer

        conversation = self.conversation()
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        before = self.observations()
        timer = StageTimer()
        timer.watch(read_private_session, kind="count", label="private_session")
        with personal_turn_session(execution) as current, timer:
            session = current.session
            private = session.conversations.get_private_session(
                conversation, current.principal_scope
            )
            self.assertIsNotNone(private)
            key = dict(
                scope=CommandIdempotencyScope("receipt.test", "local.http", "test"),
                idempotency_key="receipt-observation",
            )
            reservation = session.idempotency.reserve(
                **key,
                request_digest="sha256:" + "f" * 64,
                now="2026-01-01T00:00:00Z",
                expires_at="2026-01-02T00:00:00Z",
                selected_provider_id=None,
                invocation_id=None,
            )
            self.assertEqual(
                session.conversations.get_private_session(conversation, current.principal_scope),
                private,
            )
            completed = session.idempotency.complete(
                **key,
                expected_reservation=reservation.record,
                now="2026-01-01T00:00:01Z",
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
            )
            self.assertEqual(session.idempotency.get(**key), completed)
            self.assertEqual(
                session.conversations.get_private_session(conversation, current.principal_scope),
                private,
            )
        calls = [row for row in timer.snapshot()["calls"] if row["boundary"] == "private_session"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.observations(), before)

    def test_reservation_uses_its_exact_entry_expiry_and_reclaims_an_expired_key(self):
        from branespace.kernel.domain.governance.command_idempotency import (
            CommandIdempotencyReservationState,
            CommandIdempotencyScope,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        key = dict(
            scope=CommandIdempotencyScope("receipt.expiry", "local.http", "test"),
            idempotency_key="receipt-expiry",
        )
        t0, t1, t2 = (f"2026-01-0{day}T00:00:00Z" for day in (1, 2, 3))

        def reserve(admitted, now, end, digest):
            meter = PortableDriverCalls(root=REPOSITORY_ROOT)
            with (
                personal_turn_session(execution, reservation_time=admitted) as current,
                meter.enabled(),
                meter.measure("reserve"),
            ):
                result = current.session.idempotency.reserve(
                    **key,
                    request_digest="sha256:" + digest * 64,
                    now=now,
                    expires_at=end,
                    selected_provider_id=None,
                    invocation_id=None,
                )
            pruned = any(
                call["method"] == "execute"
                and any(site.endswith(":_prune_expired") for site in call["sites"])
                for call in meter.calls
            )
            return result, pruned

        first, pruned = reserve(t0, t0, t1, "a")
        self.assertEqual(first.state, CommandIdempotencyReservationState.RESERVED)
        self.assertFalse(pruned)
        duplicate, pruned = reserve(t0, t0, t1, "a")
        self.assertEqual(duplicate.state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS)
        self.assertFalse(pruned)
        fresh, pruned = reserve(t0, t1, t2, "b")
        self.assertEqual(fresh.state, CommandIdempotencyReservationState.RESERVED)
        self.assertTrue(pruned)
        fresh, pruned = reserve(t2, t2, "2026-01-04T00:00:00Z", "c")
        self.assertEqual(fresh.state, CommandIdempotencyReservationState.RESERVED)
        self.assertTrue(pruned)

    def test_queue_reorder_retains_unrelated_domains(self):
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)

        def reorder():
            with self.transaction() as (_, store, __):
                store.advance(record, position=2)

        self.assert_preserved(reorder)

    def test_enqueue_reads_normalized_command_fields_with_the_publication_receipt(self):
        from branespace.data_layer.common.agent_custody.inputs.command_rowsets import (
            acquire_command_rows,
        )
        from tests.support.agents.performance.timer import StageTimer

        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage, expected_history=self.storage.expected_history
            ),
        )
        self.addCleanup(inputs.close)
        initial = self.record()
        command = json.loads(self.input_content)
        with self.transaction() as (_, store, __):
            store.put(initial, content=self.input_content)
        timer = StageTimer()
        timer.watch(acquire_command_rows, kind="count", label="standalone_capture")
        with timer:
            another = inputs.enqueue(
                session_id=initial.session_id, input_id=str(uuid4()), mode="queue", command=command
            )
        self.assertEqual(another.command_object_id, initial.command_object_id)
        self.assertFalse(
            any(call["boundary"] == "standalone_capture" for call in timer.snapshot()["calls"])
        )
        self.assertEqual(inputs.command(another), command)

    def test_enqueue_and_claim_keep_checked_connection_and_grant_facts(self):
        record = self.record()
        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage,
                expected_history=self.storage.expected_history,
            ),
        )
        self.addCleanup(inputs.close)
        observed = self.enterContext(
            PreparationObservations(
                provider=self.storage,
                history=self.storage.expected_history,
                require_local=lambda: None,
            )
        )
        reads = {"catalog": 0, "authorization": 0}

        def checked_facts():
            with (
                self.storage.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):

                def read(kind):
                    reads[kind] += 1
                    return (
                        session.connections.list_records()
                        if kind == "catalog"
                        else session.scoped_permissions.list_grants()
                    )

                return tuple(
                    observed.read_in_session(
                        session,
                        ("queue-domain", kind),
                        lambda kind=kind: read(kind),
                        dependency=kind,
                    )
                    for kind in reads
                )

        before = checked_facts()
        queued = inputs.enqueue(
            session_id=record.session_id,
            input_id=record.input_id,
            mode="queue",
            command=json.loads(self.input_content),
        )
        self.assertEqual(queued.state, "pending")
        self.assertEqual(checked_facts(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})
        claimed = inputs.claim(record.session_id)
        self.assertEqual(claimed.state, "dispatching")
        self.assertEqual(claimed.input_id, record.input_id)
        self.assertEqual(checked_facts(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})

    def test_fifo_claim_loads_the_first_command_with_its_validated_input(self):
        from branespace.data_layer.common.agent_custody.inputs.command_rowsets import (
            acquire_command_rows,
        )
        from tests.support.agents.performance.timer import StageTimer

        record = self.record()
        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage,
                expected_history=self.storage.expected_history,
            ),
        )
        self.addCleanup(inputs.close)
        command = json.loads(self.input_content)
        queued = inputs.enqueue(
            session_id=record.session_id, input_id=record.input_id, mode="queue", command=command
        )
        timer = StageTimer()
        timer.watch(acquire_command_rows, kind="count", label="standalone_command")
        with timer:
            claimed, payload = inputs.claim(queued.session_id, _return_command=True)
        self.assertEqual(
            (claimed.input_id, claimed.state, payload), (queued.input_id, "dispatching", command)
        )
        self.assertFalse(
            any(call["boundary"] == "standalone_command" for call in timer.snapshot()["calls"])
        )

    def test_failed_personal_capture_invalidates_domains_and_rolls_back(self):
        record = self.record()
        before = self.observations()
        with self.storage.session(readonly=True) as session:
            commands = type(session.personal_inputs._commands)
        capture = commands.capture_fields

        def failed(store, *args, **kwargs):
            capture(store, *args, **kwargs)
            raise RuntimeError("synthetic completed capture failure")

        with (
            patch.object(commands, "capture_fields", failed),
            self.assertRaises(RuntimeError),
            self.transaction() as (_, store, __),
        ):
            store.put(record, content=self.input_content)
        after = self.observations()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))
        with self.transaction() as (_, store, __):
            self.assertIsNone(store.get(record.input_id))

    def test_substituted_capture_executes_but_reloads_connection_facts(self):
        from tests.integration.models.context.test_preparation import _catalog_probe

        record, read = self.record(), _catalog_probe(self, self.storage)
        self.assertEqual(read(), (1, 1))
        with self.storage.session(readonly=True) as session:
            commands = type(session.personal_inputs._commands)
        original = commands.capture_fields

        def capture(store, *args, **kwargs):
            result = original(store, *args, **kwargs)
            store._connection.execute("UPDATE connections SET display_name='0'")
            return result

        with (
            patch.object(commands, "capture_fields", capture),
            self.transaction() as (_, store, __),
        ):
            self.assertEqual(store.put(record, content=self.input_content), record)
        self.assertEqual(read(), (0, 0))
