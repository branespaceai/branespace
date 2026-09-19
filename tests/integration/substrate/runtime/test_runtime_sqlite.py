from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import (
    RuntimeReadError,
    SQLiteRuntimeStore,
    read_jobs,
    read_moves_for_run,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    MoveState,
    RunState,
    RuntimeValidationError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class RuntimeSQLiteIntegrationTests(unittest.TestCase):
    def test_current_transaction_variants_compose_all_runtime_mutations_atomically(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                service = RuntimeService(
                    runtime=store,
                    events=events,
                    transactions=transactions,
                )

                with transactions.transaction() as scope:
                    job = service.create_job_in_current_transaction(
                        scope=scope,
                        job_type="user.request",
                        payload={"prompt": "hello"},
                        actor_id="user",
                    )
                    running_job = service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id="system",
                    )
                    run = service.create_run_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        actor_id="system",
                    )
                    running_run = service.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id="system",
                    )
                    move = service.create_move_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        move_type="capability.request",
                        payload={"capability": "model.infer"},
                        actor_id="system",
                    )
                    running_move = service.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id="system",
                    )

                persisted_events = events.list_events()

            self.assertIs(running_job.state, JobState.RUNNING)
            self.assertIs(running_run.state, RunState.RUNNING)
            self.assertIs(running_move.state, MoveState.RUNNING)
            self.assertEqual(
                [event.event_type for event in persisted_events],
                [
                    "kernel.job.created",
                    "kernel.job.state_changed",
                    "kernel.run.created",
                    "kernel.run.state_changed",
                    "kernel.move.created",
                    "kernel.move.state_changed",
                ],
            )

    def test_outer_transaction_rolls_back_multiple_runtime_mutations_and_events(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                service = RuntimeService(
                    runtime=store,
                    events=events,
                    transactions=transactions,
                )

                with (
                    self.assertRaisesRegex(RuntimeError, "force rollback"),
                    transactions.transaction() as scope,
                ):
                    job = service.create_job_in_current_transaction(
                        scope=scope,
                        job_type="user.request",
                        payload={},
                        actor_id="user",
                    )
                    service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id="system",
                    )
                    run = service.create_run_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        actor_id="system",
                    )
                    service.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id="system",
                    )
                    raise RuntimeError("force rollback")

                row_counts = {
                    table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("jobs", "runs", "moves", "events")
                }

            self.assertEqual(
                row_counts,
                {"jobs": 0, "runs": 0, "moves": 0, "events": 0},
            )

    def test_create_and_transition_job_run_and_move_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                service = RuntimeService(
                    runtime=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                job = service.create_job(
                    job_type="user.request",
                    payload={"prompt": "hello"},
                    actor_id="user",
                )
                running_job = service.transition_job(
                    job_id=job.id,
                    state=JobState.RUNNING,
                    actor_id="system",
                )
                run = service.create_run(job_id=job.id, actor_id="system")
                running_run = service.transition_run(
                    run_id=run.id,
                    state=RunState.RUNNING,
                    actor_id="system",
                )
                move = service.create_move(
                    run_id=run.id,
                    move_type="capability.request",
                    payload={"capability": "model.infer"},
                    actor_id="system",
                )
                running_move = service.transition_move(
                    move_id=move.id,
                    state=MoveState.RUNNING,
                    actor_id="system",
                )

                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(running_job.state, JobState.RUNNING)
            self.assertEqual(running_run.state, RunState.RUNNING)
            self.assertEqual(running_move.state, MoveState.RUNNING)
            self.assertEqual(
                [event.event_type for event in events],
                [
                    "kernel.job.created",
                    "kernel.job.state_changed",
                    "kernel.run.created",
                    "kernel.run.state_changed",
                    "kernel.move.created",
                    "kernel.move.state_changed",
                ],
            )

    def test_transition_states_accept_domain_string_values_on_sqlite_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                service = RuntimeService(
                    runtime=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                job = service.create_job(job_type="user.request", payload={}, actor_id=None)
                run = service.create_run(job_id=job.id, actor_id=None)
                move = service.create_move(
                    run_id=run.id,
                    move_type="capability.request",
                    payload={},
                    actor_id=None,
                )

                running_job = service.transition_job(
                    job_id=job.id,
                    state="running",  # type: ignore[arg-type]
                    actor_id=None,
                )
                running_run = service.transition_run(
                    run_id=run.id,
                    state="running",  # type: ignore[arg-type]
                    actor_id=None,
                )
                running_move = service.transition_move(
                    move_id=move.id,
                    state="running",  # type: ignore[arg-type]
                    actor_id=None,
                )

            self.assertIs(running_job.state, JobState.RUNNING)
            self.assertIs(running_run.state, RunState.RUNNING)
            self.assertIs(running_move.state, MoveState.RUNNING)

    def test_create_run_rejects_terminal_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                service = RuntimeService(
                    runtime=SQLiteRuntimeStore(connection),
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                job = service.create_job(job_type="user.request", payload={}, actor_id=None)
                service.transition_job(job_id=job.id, state=JobState.RUNNING, actor_id=None)
                service.transition_job(job_id=job.id, state=JobState.COMPLETED, actor_id=None)

                with self.assertRaisesRegex(
                    RuntimeValidationError,
                    "cannot create run for terminal job",
                ):
                    service.create_run(job_id=job.id, actor_id=None)

    def test_create_move_rejects_terminal_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                service = RuntimeService(
                    runtime=SQLiteRuntimeStore(connection),
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                job = service.create_job(job_type="user.request", payload={}, actor_id=None)
                run = service.create_run(job_id=job.id, actor_id=None)
                service.transition_run(run_id=run.id, state=RunState.RUNNING, actor_id=None)
                service.transition_run(run_id=run.id, state=RunState.COMPLETED, actor_id=None)

                with self.assertRaisesRegex(
                    RuntimeValidationError,
                    "cannot create move for terminal run",
                ):
                    service.create_move(
                        run_id=run.id,
                        move_type="after-terminal",
                        payload={},
                        actor_id=None,
                    )

    def test_moves_are_listed_in_sequence_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                service = RuntimeService(
                    runtime=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                job = service.create_job(job_type="user.request", payload={}, actor_id=None)
                run = service.create_run(job_id=job.id, actor_id=None)
                first = service.create_move(
                    run_id=run.id, move_type="first", payload={}, actor_id=None
                )
                second = service.create_move(
                    run_id=run.id,
                    move_type="second",
                    payload={},
                    actor_id=None,
                )

                moves = store.list_moves_for_run(run.id)

            self.assertEqual([move.id for move in moves], [first.id, second.id])
            self.assertEqual([move.sequence for move in moves], [1, 2])

    def test_runtime_payloads_reject_non_string_mapping_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)

                with self.assertRaises(RuntimeValidationError):
                    store.create_job(job_type="user.request", payload={1: "integer key"})

                row_count = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

            self.assertEqual(row_count, 0)

    def test_runtime_store_rejects_raw_secret_job_payload_without_writing_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)

                with self.assertRaises(RuntimeValidationError):
                    store.create_job(
                        job_type="user.request",
                        payload={"auth": {"access_token": "raw-token"}},
                    )

                row_count = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

            self.assertEqual(row_count, 0)

    def test_runtime_store_rejects_raw_secret_move_payload_without_writing_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                job = store.create_job(
                    job_type="user.request",
                    payload={"token_budget": 4096},
                )
                run = store.create_run(job_id=job.id)

                with self.assertRaises(RuntimeValidationError):
                    store.create_move(
                        run_id=run.id,
                        move_type="capability.request",
                        payload={"api_key": "raw-secret"},
                    )

                row_count = connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0]

            self.assertEqual(row_count, 0)

    def test_read_jobs_reports_invalid_persisted_payload_as_runtime_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "job-with-raw-secret",
                        "user.request",
                        JobState.QUEUED.value,
                        '{"api_key":"raw-secret"}',
                    ),
                )

            with self.assertRaisesRegex(
                RuntimeReadError,
                "runtime jobs contain invalid data",
            ):
                read_jobs(database_path(app_home), limit=50)

    def test_read_jobs_rejects_duplicate_payload_members_before_secret_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "job-with-shadowed-raw-secret",
                        "user.request",
                        JobState.QUEUED.value,
                        '{"api_key":"raw-secret","api_key":{"$secret_ref":"os:test"}}',
                    ),
                )

            with self.assertRaisesRegex(
                RuntimeReadError,
                "runtime jobs contain invalid data",
            ):
                read_jobs(database_path(app_home), limit=50)

    def test_read_moves_reports_invalid_persisted_payload_as_runtime_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteRuntimeStore(connection)
                job = store.create_job(job_type="user.request", payload={})
                run = store.create_run(job_id=job.id)
                connection.execute(
                    """
                    INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "move-with-raw-secret",
                        run.id,
                        1,
                        "capability.request",
                        MoveState.PENDING.value,
                        '{"api_key":"raw-secret"}',
                    ),
                )

            with self.assertRaisesRegex(
                RuntimeReadError,
                "runtime moves contain invalid data",
            ):
                read_moves_for_run(database_path(app_home), run_id=run.id, limit=50)

    def test_read_jobs_contains_excessively_nested_payload_as_runtime_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            depth = 990
            payload_json = '{"nested":' * depth + "null" + "}" * depth

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "job-with-deep-payload",
                        "user.request",
                        JobState.QUEUED.value,
                        payload_json,
                    ),
                )

            with self.assertRaisesRegex(
                RuntimeReadError,
                "runtime jobs contain invalid data",
            ):
                read_jobs(database_path(app_home), limit=50)


if __name__ == "__main__":
    unittest.main()
