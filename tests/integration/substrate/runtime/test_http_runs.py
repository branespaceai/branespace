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
    Run,
    RunState,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.runtime.test_runtime_adapters import runtime_client


class HttpRunSurfaceTests(unittest.TestCase):
    def test_runs_endpoint_returns_bounded_job_scoped_runtime_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            job = create_job(app_home, job_type="user.request")
            unrelated_job = create_job(app_home, job_type="maintenance.index")
            first = create_run(app_home, job_id=job.id)
            second = create_run(app_home, job_id=job.id)
            create_run(app_home, job_id=unrelated_job.id)
            running_first = transition_run(
                app_home,
                run_id=first.id,
                state=RunState.RUNNING,
            )
            expected_runs = tuple(
                sorted(
                    (running_first, second),
                    key=lambda run: (run.created_at, run.id),
                )
            )[:1]

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/runs",
                params={"job_id": job.id, "limit": 1},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "job_id": job.id,
                    "limit": 1,
                    "returned_count": 1,
                    "runs": [run_response(run) for run in expected_runs],
                },
            )

    def test_runs_endpoint_reports_missing_database_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            response = runtime_client(app_home).get(
                "/api/v1/runs",
                params={"job_id": "missing-job"},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": "runtime state could not be read.",
                    "job_id": "missing-job",
                    "limit": 50,
                    "returned_count": 0,
                    "runs": [],
                },
            )
            self.assertFalse(database_path(app_home).exists())

    def test_runs_endpoint_requires_job_id_query_parameter(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/runs")

            self.assertEqual(response.status_code, 422)

    def test_runs_endpoint_rejects_padded_job_id_without_server_error(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get(
                "/api/v1/runs",
                params={"job_id": " padded "},
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"], "job_id must not be empty or padded.")


def create_job(app_home: Path, *, job_type: str) -> Job:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_job(
            job_type=job_type,
            payload={},
            actor_id="system",
        )


def create_run(app_home: Path, *, job_id: str) -> Run:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_run(
            job_id=job_id,
            actor_id="system",
        )


def transition_run(app_home: Path, *, run_id: str, state: RunState) -> Run:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).transition_run(
            run_id=run_id,
            state=state,
            actor_id="system",
        )


def runtime_service(connection) -> RuntimeService:
    return RuntimeService(
        runtime=SQLiteRuntimeStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def run_response(run: Run) -> dict[str, object]:
    return {
        "id": run.id,
        "job_id": run.job_id,
        "state": run.state.value,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
    }


if __name__ == "__main__":
    unittest.main()
