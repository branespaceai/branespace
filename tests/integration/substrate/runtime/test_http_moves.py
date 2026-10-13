from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Move,
    MoveState,
    Run,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.runtime.test_runtime_adapters import runtime_client


class HttpMoveSurfaceTests(unittest.TestCase):
    def test_moves_endpoint_returns_bounded_run_scoped_runtime_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            job = create_job(app_home)
            run = create_run(app_home, job_id=job.id)
            unrelated_run = create_run(app_home, job_id=job.id)
            first = create_move(
                app_home,
                run_id=run.id,
                move_type="capability.request",
                payload={"capability": "model.infer"},
            )
            second = create_move(
                app_home,
                run_id=run.id,
                move_type="object.write",
                payload={"object_id": "object-1"},
            )
            create_move(
                app_home,
                run_id=run.id,
                move_type="artifact.emit",
                payload={},
            )
            create_move(
                app_home,
                run_id=unrelated_run.id,
                move_type="unrelated",
                payload={},
            )
            running_second = transition_move(
                app_home,
                move_id=second.id,
                state=MoveState.RUNNING,
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/moves",
                params={"run_id": run.id, "limit": 2},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "run_id": run.id,
                    "limit": 2,
                    "returned_count": 2,
                    "moves": [
                        move_response(first),
                        move_response(running_second),
                    ],
                },
            )

    def test_moves_endpoint_reports_missing_database_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            response = runtime_client(app_home).get(
                "/api/v1/moves",
                params={"run_id": "missing-run"},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": "runtime state could not be read.",
                    "run_id": "missing-run",
                    "limit": 50,
                    "returned_count": 0,
                    "moves": [],
                },
            )
            self.assertFalse(database_path(app_home).exists())

    def test_moves_endpoint_reports_invalid_persisted_payload_as_database_error(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            job = create_job(app_home)
            run = create_run(app_home, job_id=job.id)
            with closing(connect_database(database_path(app_home))) as connection:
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

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get(
                "/api/v1/moves",
                params={"run_id": run.id},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["database_error"],
                "runtime moves contain invalid data.",
            )
            self.assertEqual(response.json()["moves"], [])

    def test_moves_endpoint_requires_run_id_query_parameter(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/moves")

            self.assertEqual(response.status_code, 422)

    def test_moves_endpoint_rejects_padded_run_id_without_server_error(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get(
                "/api/v1/moves",
                params={"run_id": " padded "},
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"], "run_id must not be empty or padded.")


def create_job(app_home: Path) -> Job:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_job(
            job_type="user.request",
            payload={},
            actor_id="system",
        )


def create_run(app_home: Path, *, job_id: str) -> Run:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_run(
            job_id=job_id,
            actor_id="system",
        )


def create_move(
    app_home: Path,
    *,
    run_id: str,
    move_type: str,
    payload: dict[str, object],
) -> Move:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_move(
            run_id=run_id,
            move_type=move_type,
            payload=payload,
            actor_id="system",
        )


def transition_move(app_home: Path, *, move_id: str, state: MoveState) -> Move:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).transition_move(
            move_id=move_id,
            state=state,
            actor_id="system",
        )


def runtime_service(connection) -> RuntimeService:
    return RuntimeService(
        runtime=SQLiteRuntimeStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def move_response(move: Move) -> dict[str, object]:
    payload = to_json_compatible(move.payload)
    if not isinstance(payload, dict):
        raise AssertionError("move payload must be a JSON object")
    return {
        "id": move.id,
        "run_id": move.run_id,
        "sequence": move.sequence,
        "move_type": move.move_type,
        "state": move.state.value,
        "payload_keys": sorted(payload),
        "payload_redacted": True,
        "created_at": move.created_at,
        "updated_at": move.updated_at,
    }


if __name__ == "__main__":
    unittest.main()
