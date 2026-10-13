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
    JobState,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.runtime.test_runtime_adapters import runtime_client


class HttpJobSurfaceTests(unittest.TestCase):
    def test_jobs_endpoint_returns_bounded_deterministic_runtime_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            first = create_job(
                app_home,
                job_type="user.request",
                payload={"prompt": "first", "meta": {"priority": 1}},
            )
            second = create_job(
                app_home,
                job_type="capability.request",
                payload={"capability": "model.infer"},
            )
            third = create_job(
                app_home,
                job_type="maintenance.index",
                payload={},
            )
            running_first = transition_job(
                app_home,
                job_id=first.id,
                state=JobState.RUNNING,
            )
            expected_jobs = tuple(
                sorted(
                    (running_first, second, third),
                    key=lambda job: (job.created_at, job.id),
                )
            )[:2]

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/jobs",
                params={"limit": 2},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "limit": 2,
                    "returned_count": 2,
                    "jobs": [job_response(job) for job in expected_jobs],
                },
            )

    def test_jobs_endpoint_reports_missing_database_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            response = runtime_client(app_home).get("/api/v1/jobs")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": "runtime state could not be read.",
                    "limit": 50,
                    "returned_count": 0,
                    "jobs": [],
                },
            )
            self.assertFalse(database_path(app_home).exists())

    def test_jobs_endpoint_reports_invalid_persisted_payload_as_database_error(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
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

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get("/api/v1/jobs")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["database_error"], "runtime jobs contain invalid data."
            )
            self.assertEqual(response.json()["jobs"], [])

    def test_jobs_endpoint_does_not_echo_malformed_sqlite_text(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            job = create_job(app_home, job_type="user.request", payload={})
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE jobs
                    SET job_type = CAST(X'736b2d73656372657480' AS TEXT)
                    WHERE id = ?
                    """,
                    (job.id,),
                )

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get("/api/v1/jobs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "runtime state could not be read.")
        self.assertNotIn("sk-secret", response.text)


def create_job(app_home: Path, *, job_type: str, payload: dict[str, object]) -> Job:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).create_job(
            job_type=job_type,
            payload=payload,
            actor_id="system",
        )


def transition_job(app_home: Path, *, job_id: str, state: JobState) -> Job:
    with closing(connect_database(database_path(app_home))) as connection:
        return runtime_service(connection).transition_job(
            job_id=job_id,
            state=state,
            actor_id="system",
        )


def runtime_service(connection) -> RuntimeService:
    return RuntimeService(
        runtime=SQLiteRuntimeStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def job_response(job: Job) -> dict[str, object]:
    payload = to_json_compatible(job.payload)
    if not isinstance(payload, dict):
        raise AssertionError("job payload must be a JSON object")
    return {
        "id": job.id,
        "job_type": job.job_type,
        "state": job.state.value,
        "payload_keys": sorted(payload),
        "payload_redacted": True,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


if __name__ == "__main__":
    unittest.main()
