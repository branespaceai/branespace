"""Native Job/Run/Move persistence and selected local HTTP inspection contracts.

Disposable conformance evidence; no managed execution qualification.
"""

from __future__ import annotations

import inspect
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.composition import AppRuntimeReader
from branespace.app.services.substrate_inspection.runtime.queries import (
    list_jobs,
    list_moves,
    list_runs,
)
from branespace.data_layer.sqlite.database.manager import connect_database, initialize_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    MoveState,
    RunState,
    RuntimeValidationError,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.ports.extensions.runtime import RUNTIME_READ_FAILED_REASON, RuntimeReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.substrate_inspection.routes import runtime_router
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class RuntimeAdapterContract:
    def agent_job_reader(self):
        read = getattr(self.runtime, "read_jobs_for_agent_invocation", None)
        if read is None or read(job_type="absent", invocation_id="x", limit=1) is NotImplemented:
            self.skipTest("Adapter retains the complete Job inventory path.")
        return read

    def test_agent_job_values_and_pages_share_the_snapshot(self):
        read = self.agent_job_reader()
        identity, kind = "Invocation-É", "fixture.job.correlation"
        with self.transactions.transaction():
            for value in (
                identity.lower(),
                identity + " ",
                None,
                True,
                123,
                [identity],
                {"nested": identity},
            ):
                self.runtime.create_job(job_type=kind, payload={"agent_run_invocation_id": value})
            for _ in range(3):
                self.runtime.create_job(
                    job_type=kind, payload={"agent_run_invocation_id": identity}
                )
            self.runtime.create_job(
                job_type=kind + ".other", payload={"agent_run_invocation_id": identity}
            )
            expected = tuple(
                job
                for job in self.runtime.list_jobs()
                if job.job_type == kind and job.payload.get("agent_run_invocation_id") == identity
            )
            actual = tuple(
                job
                for offset in range(3)
                for job in read(job_type=kind, invocation_id=identity, limit=1, offset=offset)
            )
            self.assertEqual(actual, expected)
            self.assertEqual(read(job_type=kind, invocation_id=identity, limit=1, offset=3), ())

    def test_agent_job_window_rejects_invalid_bounds(self):
        read = self.agent_job_reader()
        for limit in (True, 0, 101):
            with self.subTest(limit=limit), self.assertRaises(RuntimeValidationError):
                read(job_type="fixture", invocation_id="x", limit=limit)
        for offset in (True, -1, 2**63, "0"):
            with self.subTest(offset=offset), self.assertRaises(RuntimeValidationError):
                read(job_type="fixture", invocation_id="x", limit=1, offset=offset)

    def test_agent_job_duplicate_json_members_cannot_hide_a_match(self):
        read = self.agent_job_reader()
        with self.transactions.transaction():
            job = self.runtime.create_job(job_type="fixture", payload={})
            with closing(self.connection.cursor()) as cursor:
                for first, second in (("chosen", "other"), ("other", "chosen")):
                    payload = (
                        '{"agent_run_invocation_id":"'
                        + first
                        + '","agent_run_invocation_id":"'
                        + second
                        + '"}'
                    )
                    query = "UPDATE jobs SET payload_json=:payload WHERE id=:job_id"
                    if type(self.runtime).__name__ == "PostgreSQLRuntimeStore":
                        query = query.replace(":payload", "%(payload)s").replace(
                            ":job_id", "%(job_id)s"
                        )
                    cursor.execute(query, {"payload": payload, "job_id": job.id})
                    with self.subTest(first=first), self.assertRaises(RuntimeReadError):
                        read(job_type="fixture", invocation_id="chosen", limit=1)

    def service(self, runtime=None, events=None, transactions=None):
        return RuntimeService(
            runtime=self.runtime if runtime is None else runtime,
            events=self.events if events is None else events,
            transactions=self.transactions if transactions is None else transactions,
        )

    def graph(self):
        return BraneRegistryService(
            branes=self.branes,
            relations=self.relations,
            events=self.events,
            transactions=self.transactions,
        )

    def running(self, scope):
        service = self.service()
        job = service.create_job_in_current_transaction(
            scope=scope, job_type="user.request", payload={"request": "synthetic"}, actor_id="user"
        )
        service.transition_job_in_current_transaction(
            scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="user"
        )
        run = service.create_run_in_current_transaction(
            scope=scope, job_id=job.id, actor_id="agent"
        )
        service.transition_run_in_current_transaction(
            scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="agent"
        )
        move = service.create_move_in_current_transaction(
            scope=scope,
            run_id=run.id,
            move_type="capability.request",
            payload={"capability": "model.infer"},
            actor_id="agent",
        )
        service.transition_move_in_current_transaction(
            scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id="agent"
        )
        return job, run, move

    def test_runtime_graph_and_events_share_caller_transaction_and_survive_reopen(self):
        service = self.service()
        with self.transactions.transaction() as scope:
            for participant in (self.runtime, self.events, self.branes, self.relations):
                self.transactions.require_active_for_connection(
                    scope, connection=participant._connection
                )
            conversation = self.graph().create_brane_in_current_transaction(
                scope=scope, brane_type="conversation", actor_id="user"
            )
            job, run, move = self.running(scope)
            relation = self.graph().create_relation_in_current_transaction(
                scope=scope,
                relation_type="test.conversation.runtime",
                participants=(
                    RelationParticipant(
                        role="conversation",
                        target_type="brane",
                        target_id=conversation.id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="job", target_type="job", target_id=job.id, position=2
                    ),
                    RelationParticipant(
                        role="run", target_type="run", target_id=run.id, position=3
                    ),
                    RelationParticipant(
                        role="move", target_type="move", target_id=move.id, position=4
                    ),
                ),
                actor_id="agent",
            )
            service.transition_move_in_current_transaction(
                scope=scope, move_id=move.id, state=MoveState.COMPLETED, actor_id="agent"
            )
            service.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.COMPLETED, actor_id="agent"
            )
            service.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.COMPLETED, actor_id="user"
            )
        with self.open_other() as connection:
            runtime, events, branes, relations, _ = self.participants(connection)
            self.assertEqual(runtime.get_job(job.id).state, JobState.COMPLETED)
            self.assertEqual(runtime.get_run(run.id).state, RunState.COMPLETED)
            self.assertEqual(runtime.get_move(move.id).state, MoveState.COMPLETED)
            self.assertEqual(runtime.list_jobs(), (runtime.get_job(job.id),))
            self.assertEqual(runtime.list_runs_for_job(job.id), (runtime.get_run(run.id),))
            self.assertEqual(runtime.list_moves_for_run(run.id), (runtime.get_move(move.id),))
            self.assertEqual(branes.get_brane(conversation.id), conversation)
            self.assertEqual(relations.get_relation(relation.id), relation)
            facts = events.list_events()[len(self.initial_events) :]
            self.assertEqual(
                [fact.event_type for fact in facts],
                [
                    "kernel.brane.created",
                    "kernel.job.created",
                    "kernel.job.state_changed",
                    "kernel.run.created",
                    "kernel.run.state_changed",
                    "kernel.move.created",
                    "kernel.move.state_changed",
                    "kernel.relation.created",
                    "kernel.move.state_changed",
                    "kernel.run.state_changed",
                    "kernel.job.state_changed",
                ],
            )
            self.assertEqual(facts[1].payload["job_id"], job.id)
            self.assertEqual(facts[3].payload["job_id"], job.id)
            self.assertEqual(facts[5].payload["run_id"], run.id)
            self.assertEqual(facts[7].id, relation.source_event_id)
            self.assertEqual(facts[8].payload["move_id"], move.id)
            self.assertEqual(facts[10].payload["to_state"], "completed")
            self.assertEqual([fact.sequence for fact in facts], sorted({f.sequence for f in facts}))

    def test_event_failure_rolls_back_runtime_graph_and_all_prior_facts(self):
        with self.assertRaises(LookupError), self.transactions.transaction() as scope:
            conversation = self.graph().create_brane_in_current_transaction(
                scope=scope, brane_type="conversation", actor_id="user"
            )
            with patch.object(self.events, "append", side_effect=LookupError("injected")):
                self.running(scope)
        self.transactions.require_rolled_back(scope)
        self.assertEqual(self.runtime.list_jobs(), ())
        self.assertEqual(self.events.list_events(), self.initial_events)
        self.assertIsNone(self.branes.get_brane(conversation.id))

    def test_invalid_and_terminal_transitions_do_not_append_or_spawn_children(self):
        service = self.service()
        with self.transactions.transaction() as scope:
            job, run, move = self.running(scope)
        for action in (
            lambda: service.transition_job(job_id=job.id, state=JobState.QUEUED, actor_id="user"),
            lambda: service.transition_run(run_id=run.id, state=RunState.QUEUED, actor_id="agent"),
            lambda: service.transition_move(
                move_id=move.id, state=MoveState.PENDING, actor_id="agent"
            ),
        ):
            with self.assertRaises(RuntimeValidationError):
                action()
        self.assertEqual(len(self.events.list_events()) - len(self.initial_events), 6)
        service.transition_move(move_id=move.id, state=MoveState.COMPLETED, actor_id="agent")
        service.transition_run(run_id=run.id, state=RunState.COMPLETED, actor_id="agent")
        service.transition_job(job_id=job.id, state=JobState.COMPLETED, actor_id="user")
        for action in (
            lambda: service.create_run(job_id=job.id, actor_id="agent"),
            lambda: service.create_move(
                run_id=run.id, move_type="next", payload={}, actor_id="agent"
            ),
            lambda: service.transition_move(
                move_id=move.id, state=MoveState.RUNNING, actor_id="agent"
            ),
        ):
            with self.assertRaises(RuntimeValidationError):
                action()
        self.assertEqual(len(self.events.list_events()) - len(self.initial_events), 9)
        self.assertEqual(len(self.runtime.list_moves_for_run(run.id)), 1)

    def test_missing_parent_and_payload_errors_leave_caller_transaction_usable(self):
        with self.transactions.transaction():
            with self.assertRaises(RuntimeValidationError):
                self.runtime.create_run(job_id="absent")
            with self.assertRaises(RuntimeValidationError):
                self.runtime.create_move(run_id="absent", move_type="test", payload={})
            for payload in (
                {1: "invalid"},
                {"invalid": float("nan")},
                {"secret": SecretValue("x")},
            ):
                with self.assertRaises(RuntimeValidationError):
                    self.runtime.create_job(job_type="test", payload=payload)
            job = self.runtime.create_job(job_type="test", payload={"unicode": "č", "nested": [1]})
        self.assertEqual(self.runtime.list_jobs(), (job,))
        self.assertEqual(job.payload["nested"], (1,))
        self.assertIsNone(self.runtime.get_job("absent"))
        self.assertIsNone(self.runtime.get_run("absent"))
        self.assertIsNone(self.runtime.get_move("absent"))

    def test_move_sequence_is_per_run_and_confirmed_rollback_does_not_leave_a_gap(self):
        with self.transactions.transaction() as scope:
            job, run, first = self.running(scope)
        with self.assertRaises(LookupError), self.transactions.transaction() as scope:
            aborted = self.service().create_move_in_current_transaction(
                scope=scope, run_id=run.id, move_type="next", payload={}, actor_id="agent"
            )
            raise LookupError("injected")
        second = self.service().create_move(
            run_id=run.id, move_type="next", payload={}, actor_id="agent"
        )
        other_run = self.service().create_run(job_id=job.id, actor_id="agent")
        other = self.service().create_move(
            run_id=other_run.id, move_type="next", payload={}, actor_id="agent"
        )
        self.assertEqual((first.sequence, second.sequence, other.sequence), (1, 2, 1))
        self.assertIsNone(self.runtime.get_move(aborted.id))

    def test_short_inspection_reads_one_run_and_its_exact_move_prefix(self):
        from branespace.kernel.ports.extensions.runtime import RunInspectionPrefix
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        with self.transactions.transaction():
            job = self.runtime.create_job(job_type="test", payload={"title": "inspection"})
            run = self.runtime.create_run(job_id=job.id)
            self.assertEqual(
                self.runtime.read_inspection_prefix(job.id), RunInspectionPrefix(job, run, ())
            )
            moves = tuple(
                self.runtime.create_move(run_id=run.id, move_type="test", payload={"i": i})
                for i in range(100)
            )
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with meter.enabled(), meter.measure("inspection"):
                actual = self.runtime.read_inspection_prefix(job.id)
            self.assertEqual(actual, RunInspectionPrefix(job, run, moves))
            self.assertEqual(meter.report()["windows"]["inspection"]["product"]["execute"], 1)
            with patch.object(self.runtime, "get_job", wraps=self.runtime.get_job):
                self.assertIs(self.runtime.read_inspection_prefix(job.id), NotImplemented)
            self.runtime.create_move(run_id=run.id, move_type="overflow", payload={})
            self.assertIs(self.runtime.read_inspection_prefix(job.id), NotImplemented)
            self.runtime.create_run(job_id=job.id)
            self.assertIs(self.runtime.read_inspection_prefix(job.id), NotImplemented)

    def test_move_allocation_checks_parent_without_a_separate_parent_read(self):
        with self.transactions.transaction():
            job = self.runtime.create_job(job_type="test", payload={})
            run = self.runtime.create_run(job_id=job.id)
            with patch.object(self.runtime, "get_run", side_effect=AssertionError("parent reread")):
                with self.assertRaises(RuntimeValidationError):
                    self.runtime.create_move(run_id=str(uuid4()), move_type="test", payload={})
                payload = {"unicode": "č" * 12_000}
                first = self.runtime.create_move(run_id=run.id, move_type="test", payload=payload)
                second = self.runtime.create_move(run_id=run.id, move_type="test", payload={})
            self.assertEqual((first.sequence, second.sequence), (1, 2))
            self.assertEqual(first.payload, payload)
        self.assertEqual(self.runtime.list_moves_for_run(run.id), (first, second))

    def test_independent_writers_allocate_one_ordered_move_and_event_each(self):
        with self.transactions.transaction() as scope:
            _, run, first = self.running(scope)

        def create(_):
            with self.open_other() as connection:
                runtime, events, _, _, transactions = self.participants(connection)
                return self.service(runtime, events, transactions).create_move(
                    run_id=run.id, move_type="next", payload={}, actor_id="agent"
                )

        with ThreadPoolExecutor(max_workers=4) as executor:
            created = tuple(executor.map(create, range(4)))
        self.assertEqual(sorted(move.sequence for move in created), [2, 3, 4, 5])
        self.assertEqual(
            [move.sequence for move in self.runtime.list_moves_for_run(run.id)], [1, 2, 3, 4, 5]
        )
        move_facts = tuple(
            event
            for event in self.events.list_events()
            if event.event_type == "kernel.move.created"
        )
        self.assertEqual([event.payload["sequence"] for event in move_facts], [1, 2, 3, 4, 5])
        self.assertEqual(move_facts[0].payload["move_id"], first.id)

    def test_foreign_and_expired_scope_cannot_mutate_runtime(self):
        with self.open_other() as connection:
            *_, other_transactions = self.participants(connection)
            with (
                other_transactions.transaction() as foreign,
                self.assertRaises(TransactionScopeError),
            ):
                self.service().create_job_in_current_transaction(
                    scope=foreign, job_type="test", payload={}, actor_id="user"
                )
        with self.transactions.transaction() as expired:
            pass
        with self.assertRaises(TransactionScopeError):
            self.service().create_job_in_current_transaction(
                scope=expired, job_type="test", payload={}, actor_id="user"
            )
        self.assertEqual(self.runtime.list_jobs(), ())
        self.assertEqual(self.events.list_events(), self.initial_events)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRuntimeAdapterTests(RuntimeAdapterContract, unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.native = initialize_fixture(self)
        self.connection = self.enterContext(self.open_other())
        self.runtime, self.events, self.branes, self.relations, self.transactions = (
            self.participants(self.connection)
        )
        self.initial_events = self.events.list_events()

    def open_other(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        return open_connection(self.native.runtime)

    def participants(self, connection):
        from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
        from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
        from branespace.data_layer.oracle.substrate.events import OracleEventStore
        from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        transactions = OracleUnitOfWork(connection)
        return (
            OracleRuntimeStore(connection, transactions),
            OracleEventStore(connection, transactions),
            OracleBraneStore(connection, transactions),
            OracleRelationStore(connection, transactions),
            transactions,
        )

    def test_large_runtime_payloads_and_types_round_trip_through_kernel_service(self):
        payload = {"large": "東京🙂" * 17000, "empty": "", "null": None}
        service = self.service()
        job = service.create_job(job_type="work." + "é" * 6000, payload=payload, actor_id=None)
        run = service.create_run(job_id=job.id, actor_id=None)
        move = service.create_move(
            run_id=run.id, move_type="step." + "é" * 6000, payload=payload, actor_id=None
        )
        with self.open_other() as connection:
            runtime, *_ = self.participants(connection)
            self.assertEqual(runtime.get_job(job.id), job)
            self.assertEqual(runtime.get_move(move.id), move)

    def test_invocation_reads_use_exact_typed_correlation_before_pagination(self):
        invocation, kind = "Invocation-É", "work." + "é" * 6000
        with self.transactions.transaction():
            for value in (invocation.lower(), None, True, 123, [invocation], {"x": invocation}):
                self.runtime.create_job(job_type=kind, payload={"invocation_id": value})
            wanted = self.runtime.create_job(job_type=kind, payload={"invocation_id": invocation})
            self.runtime.create_job(job_type=kind + "other", payload={"invocation_id": invocation})
        self.assertEqual(
            self.runtime.read_jobs_for_invocation(job_type=kind, invocation_id=invocation, limit=1),
            (wanted,),
        )

    def test_runtime_inspection_bounds_precede_native_reads(self):
        operations = (
            lambda limit: self.runtime.read_jobs(limit=limit),
            lambda limit: self.runtime.read_runs_for_job(job_id="absent", limit=limit),
            lambda limit: self.runtime.read_jobs_for_invocation(
                job_type="test", invocation_id="x", limit=limit
            ),
            lambda limit: self.runtime.read_moves_for_run(run_id="absent", limit=limit),
        )
        with patch(
            "branespace.data_layer.oracle.extensions.runtime.rows",
            side_effect=AssertionError("native read"),
        ):
            for limit in (True, 0, 101):
                for operation in operations:
                    with self.assertRaises(RuntimeValidationError):
                        operation(limit)
            for boundary in (True, -1, 2**63):
                with self.assertRaises(RuntimeValidationError):
                    self.runtime.read_moves_for_run(
                        run_id="absent", limit=1, after_sequence=boundary
                    )

    def test_count_and_move_pagination_keep_the_callers_snapshot(self):
        with self.transactions.transaction() as scope:
            job, run, move = self.running(scope)
        with self.transactions.read_snapshot():
            self.assertEqual(self.runtime.count_moves_for_run(run_id=run.id), 1)
            current_move = self.runtime.get_move(move.id)
            with self.open_other() as connection:
                runtime, events, _, _, transactions = self.participants(connection)
                second = self.service(runtime, events, transactions).create_move(
                    run_id=run.id, move_type="next", payload={}, actor_id=None
                )
            self.assertEqual(self.runtime.count_moves_for_run(run_id=run.id), 1)
            self.assertEqual(
                self.runtime.read_moves_for_run(run_id=run.id, limit=1), (current_move,)
            )
        self.assertEqual(self.runtime.count_moves_for_run(run_id=run.id), 2)
        self.assertEqual(
            self.runtime.read_moves_for_run(run_id=run.id, limit=1, after_sequence=1), (second,)
        )
        self.assertEqual(self.runtime.read_jobs(limit=1)[0].id, job.id)
        self.assertEqual(self.runtime.read_runs_for_job(job_id=job.id, limit=1)[0].id, run.id)

    def test_corrupt_payload_fails_the_whole_page_without_decoder_context(self):
        with self.transactions.transaction() as scope:
            job, run, move = self.running(scope)
        with self.transactions.transaction(), self.connection.cursor() as cursor:
            for table, identity in (("jobs", job.id), ("moves", move.id)):
                cursor.execute(
                    f"UPDATE {table} SET payload_json=:body WHERE id=:id",
                    body='{"ordinary":"one","ordinary":"two"}',
                    id=identity,
                )
        for operation in (
            lambda: self.runtime.read_jobs(limit=100),
            lambda: self.runtime.read_moves_for_run(run_id=run.id, limit=100),
        ):
            with self.assertRaises(RuntimeReadError) as error:
                operation()
            self.assertIsNone(error.exception.__context__)
            self.assertNotIn("ordinary", str(error.exception))

    def test_forced_type_index_collision_cannot_return_another_job_type(self):
        with patch(
            "branespace.data_layer.oracle.extensions.runtime._type_key", return_value=b"x" * 32
        ):
            self.service().create_job(
                job_type="first", payload={"invocation_id": "x"}, actor_id=None
            )
            with self.assertRaises(RuntimeReadError):
                self.runtime.read_jobs_for_invocation(job_type="second", invocation_id="x", limit=1)

    def test_lost_commit_ack_retains_one_job_without_replay(self):
        with (
            self.native.session(lost="commit") as session,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            runtime, events, _, _, transactions = self.participants(session.connection)
            self.service(runtime, events, transactions).create_job(
                job_type="test.unknown", payload={}, actor_id=None
            )
        self.assertEqual(len(self.runtime.list_jobs()), 1)
        self.assertEqual(len(self.events.list_events()) - len(self.initial_events), 1)

    def test_every_runtime_mutation_requires_an_owned_live_writer(self):
        from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        calls = (
            lambda store: store.create_job(job_type="test", payload={}),
            lambda store: store.create_run(job_id="absent"),
            lambda store: store.create_move(run_id="absent", move_type="test", payload={}),
            lambda store: store.update_job_state(job_id="absent", state=JobState.RUNNING),
            lambda store: store.update_run_state(run_id="absent", state=RunState.RUNNING),
            lambda store: store.update_move_state(move_id="absent", state=MoveState.RUNNING),
        )
        for call in calls:
            with self.assertRaises(TransactionScopeError):
                call(self.runtime)
        wrong_manager = OracleRuntimeStore(self.connection, OracleUnitOfWork(self.connection))
        with self.open_other() as other, self.transactions.transaction():
            wrong_connection = OracleRuntimeStore(other, self.transactions)
            for store in (wrong_manager, wrong_connection):
                for call in calls:
                    with self.assertRaises(TransactionScopeError):
                        call(store)

    def test_existing_runtime_port_signatures_match(self):
        from branespace.kernel.ports.extensions.runtime import RuntimeStore

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        for name, method in vars(RuntimeStore).items():
            if not name.startswith("_") and callable(method):
                with self.subTest(name=name):
                    self.assertEqual(shape(getattr(self.runtime, name)), shape(method))


class SQLiteRuntimeAdapterTests(RuntimeAdapterContract, unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = initialize_database(home)
        self.connection = self.enterContext(self.open_other())
        self.runtime, self.events, self.branes, self.relations, self.transactions = (
            self.participants(self.connection)
        )
        self.initial_events = self.events.list_events()

    def open_other(self):
        return closing(connect_database(self.path))

    def participants(self, connection):
        return (
            SQLiteRuntimeStore(connection),
            SQLiteEventStore(connection),
            SQLiteBraneStore(connection),
            SQLiteRelationStore(connection),
            SQLiteUnitOfWork(connection),
        )


class PostgreSQLRuntimeAdapterTests(RuntimeAdapterContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        self.destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_runtime_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        initialize_conversation_proof(self.destination)
        self.connection = self.enterContext(self.open_other())
        self.runtime, self.events, self.branes, self.relations, self.transactions = (
            self.participants(self.connection)
        )
        self.initial_events = self.events.list_events()

    def open_other(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        return open_connection(self.destination)

    def participants(self, connection):
        from branespace.data_layer.postgresql.extensions.runtime import PostgreSQLRuntimeStore
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.substrate.graph import (
            PostgreSQLBraneStore,
            PostgreSQLRelationStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        transactions = PostgreSQLUnitOfWork(connection)
        return (
            PostgreSQLRuntimeStore(connection, transactions),
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLBraneStore(connection, transactions),
            PostgreSQLRelationStore(connection, transactions),
            transactions,
        )

    def test_every_mutation_requires_exact_active_unit_of_work(self):
        from branespace.data_layer.postgresql.extensions.runtime import PostgreSQLRuntimeStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        calls = (
            lambda store: store.create_job(job_type="test", payload={}),
            lambda store: store.create_run(job_id="absent"),
            lambda store: store.create_move(run_id="absent", move_type="test", payload={}),
            lambda store: store.update_job_state(job_id="absent", state=JobState.RUNNING),
            lambda store: store.update_run_state(run_id="absent", state=RunState.RUNNING),
            lambda store: store.update_move_state(move_id="absent", state=MoveState.RUNNING),
        )
        for call in calls:
            with self.assertRaises(TransactionScopeError):
                call(self.runtime)
        wrong_manager = PostgreSQLRuntimeStore(
            self.connection, PostgreSQLUnitOfWork(self.connection)
        )
        with self.open_other() as connection:
            wrong_connection = PostgreSQLRuntimeStore(connection, self.transactions)
            with self.transactions.transaction():
                for store in (wrong_manager, wrong_connection):
                    for call in calls:
                        with self.assertRaises(TransactionScopeError):
                            call(store)
        self.assertEqual(self.runtime.list_jobs(), ())

    def test_lost_commit_acknowledgement_retains_one_canonical_job_without_replay(self):
        import psycopg

        class LostAcknowledgement:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, query, *args, **kwargs):
                result = self.connection.execute(query, *args, **kwargs)
                if query == "COMMIT":
                    raise psycopg.OperationalError("injected lost acknowledgement")
                return result

        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.open_other() as connection,
        ):
            runtime, events, _, _, transactions = self.participants(LostAcknowledgement(connection))
            self.service(runtime, events, transactions).create_job(
                job_type="test", payload={}, actor_id="user"
            )
        jobs = self.runtime.list_jobs()
        events = self.events.list_events()[len(self.initial_events) :]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, "kernel.job.created")
        self.assertEqual(events[0].payload["job_id"], jobs[0].id)


PRIVATE_MARKER = "private-runtime-inspection-marker"


def runtime_client(home, provider=None):
    app = FastAPI()
    reader = AppRuntimeReader(app_home=home, storage_provider=provider)
    app.state.services = HttpServices(
        status_service=StaticStatusService(KernelStatus(checks=())),
        runtime_job_reader=reader,
        runtime_run_reader=reader,
        runtime_move_reader=reader,
    )
    app.include_router(runtime_router)
    return TestClient(app)


class ObservedProvider:
    def __init__(self, delegate, *, snapshot_failure=False, close_failure=False, foreign=None):
        self.delegate, self.foreign = delegate, foreign
        self.snapshot_failure, self.close_failure = snapshot_failure, close_failure
        self.readonly_arguments = []

    def __bool__(self):
        return False

    @contextmanager
    def session(self, *, readonly=False):
        self.readonly_arguments.append(readonly)
        with self.delegate.session(readonly=readonly) as session:
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                    if self.snapshot_failure:
                        raise TransactionRollbackOutcomeUnknownError(PRIVATE_MARKER)

            if self.foreign is not None:
                session.runtime = self.foreign
            with patch.object(session, "read_snapshot", snapshot):
                yield session
        if self.close_failure:
            raise RuntimeReadError(PRIVATE_MARKER)


class RuntimeCases:
    def create(self):
        with self.writer.session() as session:
            service = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session
            )
            job = service.create_job(
                job_type="fixture.request", payload={"prompt": PRIVATE_MARKER}, actor_id="system"
            )
            run = service.create_run(job_id=job.id, actor_id="system")
            move = service.create_move(
                run_id=run.id,
                move_type="fixture.step",
                payload={"content": PRIVATE_MARKER},
                actor_id="system",
            )
            return job, run, move

    def read_all(self, provider=None):
        values = dict(
            home=self.absent_home, storage_provider=self.provider if provider is None else provider
        )
        return (
            ("jobs", list_jobs(**values)),
            ("runs", list_runs(**values, job_id=self.job.id)),
            ("moves", list_moves(**values, run_id=self.run.id)),
        )

    def update(self, sql, parameters):
        with self.writer.session() as session, session.transaction():
            session._connection.execute(sql, parameters)

    def assert_unavailable(self, collection, result, *, invalid=False):
        self.assertEqual(
            result.database_error,
            f"runtime {collection} contain invalid data."
            if invalid
            else RUNTIME_READ_FAILED_REASON,
        )
        self.assertEqual(getattr(result, collection), ())
        self.assertEqual(result.returned_count, 0)
        self.assertNotIn(PRIVATE_MARKER, repr(result))

    def test_real_http_exact_parents_limits_redaction_and_reopen(self):
        other_job, other_run, _ = self.create()
        with self.writer.session() as session:
            service = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session
            )
            second_run = service.create_run(job_id=self.job.id, actor_id="system")
            second_move = service.create_move(
                run_id=self.run.id, move_type="fixture.later", payload={}, actor_id="system"
            )
        for table in ("jobs", "runs"):
            self.update(
                f"UPDATE {table} SET created_at={self.placeholder}", ("2026-10-06T00:00:00.000Z",)
            )
        expected_job = min((self.job, other_job), key=lambda row: row.id)
        expected_run = min((self.run, second_run), key=lambda row: row.id)
        for _ in range(2):
            with runtime_client(self.absent_home, self.provider) as client:
                jobs = client.get("/api/v1/jobs", params={"limit": 1})
                runs = client.get("/api/v1/runs", params={"job_id": self.job.id, "limit": 1})
                moves = client.get("/api/v1/moves", params={"run_id": self.run.id, "limit": 1})
                foreign = client.get("/api/v1/runs", params={"job_id": self.job.id.upper()})
            for response in (jobs, runs, moves, foreign):
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIsNone(response.json()["database_error"])
                self.assertNotIn(PRIVATE_MARKER, response.text)
            self.assertEqual(jobs.json()["jobs"][0]["id"], expected_job.id)
            self.assertEqual(runs.json()["runs"][0]["id"], expected_run.id)
            self.assertEqual(moves.json()["moves"][0]["id"], self.move.id)
            self.assertEqual(foreign.json()["runs"], [])
            self.assertTrue(jobs.json()["jobs"][0]["payload_redacted"])
            self.assertEqual(jobs.json()["jobs"][0]["payload_keys"], ["prompt"])
            self.assertEqual(moves.json()["moves"][0]["payload_keys"], ["content"])
            self.assertNotIn(other_run.id, runs.text)
            self.assertNotIn(second_move.id, moves.text)
        self.assertFalse(self.absent_home.exists())

    def test_raw_secret_projection_is_rejected_without_partial_disclosure(self):
        self.create()
        for table, identity in (("jobs", self.job.id), ("moves", self.move.id)):
            self.update(
                f"UPDATE {table} SET payload_json={self.placeholder} WHERE id={self.placeholder}",
                ('{"api_key":"' + PRIVATE_MARKER + '"}', identity),
            )
        for kind, result in self.read_all():
            if kind != "runs":
                self.assert_unavailable(kind, result, invalid=True)

    def test_duplicate_json_members_are_rejected_by_bounded_and_direct_reads(self):
        for table, identity in (("jobs", self.job.id), ("moves", self.move.id)):
            self.update(
                f"UPDATE {table} SET payload_json={self.placeholder} WHERE id={self.placeholder}",
                ('{"prompt":1,"prompt":2}', identity),
            )
        for kind, result in self.read_all():
            if kind != "runs":
                self.assert_unavailable(kind, result, invalid=True)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            for reader, identity in (
                (session.runtime.get_job, self.job.id),
                (session.runtime.get_move, self.move.id),
            ):
                with self.assertRaises(RuntimeValidationError):
                    reader(identity)

    def test_explicit_falsey_provider_is_retained_without_home_fallback(self):
        observed = ObservedProvider(self.provider)
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("fallback"),
        ) as select:
            for _, result in self.read_all(observed):
                self.assertIsNone(result.database_error)
                self.assertEqual(result.returned_count, 1)
        select.assert_not_called()
        self.assertEqual(observed.readonly_arguments, [True] * 3)
        self.assertFalse(self.absent_home.exists())

    def test_snapshot_and_session_failures_disclose_no_rows_or_raw_diagnostic(self):
        for faults in ({"snapshot_failure": True}, {"close_failure": True}):
            with self.subTest(faults=faults):
                for kind, result in self.read_all(ObservedProvider(self.provider, **faults)):
                    self.assert_unavailable(kind, result)

    def test_foreign_participant_and_identity_are_rejected(self):
        with self.provider.session(readonly=True) as foreign:
            for kind, result in self.read_all(
                ObservedProvider(self.provider, foreign=foreign.runtime)
            ):
                self.assert_unavailable(kind, result)
        for kind, result in self.read_all(self.foreign_pin()):
            self.assert_unavailable(kind, result)

    def test_bounds_and_parent_validation_precede_storage(self):
        provider = Mock()
        for query, selector in (
            (list_jobs, {}),
            (list_runs, {"job_id": self.job.id}),
            (list_moves, {"run_id": self.run.id}),
        ):
            for limit in (True, 0, 101):
                with self.assertRaises(ValueError):
                    query(home=self.absent_home, storage_provider=provider, limit=limit, **selector)
        for query, selector in (
            (list_runs, {"job_id": " padded"}),
            (list_moves, {"run_id": "padded "}),
        ):
            with self.assertRaises(ValueError):
                query(home=self.absent_home, storage_provider=provider, **selector)
        provider.session.assert_not_called()
        with self.provider.session(readonly=True) as session:
            for limit in (True, 0, 101):
                for reader, selector in (
                    (session.runtime.read_jobs, {}),
                    (session.runtime.read_runs_for_job, {"job_id": self.job.id}),
                    (session.runtime.read_moves_for_run, {"run_id": self.run.id}),
                ):
                    with self.assertRaises(RuntimeValidationError):
                        reader(limit=limit, **selector)


class SQLiteSelectedRuntimeInspectionTests(RuntimeCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home, self.absent_home = self.root / "home", self.root / "absent"
        initialize_selected_core(self.home)
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.writer = self.provider
        self.job, self.run, self.move = self.create()

    def foreign_pin(self):
        other = self.root / "foreign"
        initialize_selected_core(other)
        with select_core_storage(other) as selected:
            return replace(self.provider, path=selected.conversation_storage().path)

    def test_absent_and_unselected_homes_are_not_created_or_adopted(self):
        for home in (self.absent_home, self.root / "bare"):
            if home.name == "bare":
                initialize_database(home)
            for name, query, selector in (
                ("jobs", list_jobs, {}),
                ("runs", list_runs, {"job_id": self.job.id}),
                ("moves", list_moves, {"run_id": self.run.id}),
            ):
                self.assert_unavailable(name, query(home=home, **selector))
        self.assertFalse(self.absent_home.exists())

    def test_managed_service_does_not_mount_broad_runtime_inspection(self):
        app = create_managed_asgi_app(endpoint=object(), public_origin="https://managed.example")
        with closing(TestClient(app, base_url="https://managed.example")) as client:
            for suffix in ("jobs", "runs", "moves"):
                self.assertEqual(client.get("/api/v1/" + suffix).status_code, 404)


class PostgreSQLSelectedRuntimeInspectionTests(RuntimeCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.absent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.writer = self.provider(operator=True)
        self.provider = self.provider()
        self.job, self.run, self.move = self.create()

    def foreign_pin(self):
        return replace(self.provider, expected_store_id=str(uuid4()))
