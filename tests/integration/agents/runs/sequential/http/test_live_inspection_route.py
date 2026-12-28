from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application import main as server_main
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
    SequentialHttpLiveInspectionProbe,
    _mint_sequential_http_live_inspection_probe,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from tests.integration.agents.runs.sequential.http import (
    test_sqlite_metadata as http_metadata_cases,
)

_AUTHORITY_TOKEN = "route-live-inspection-authority"
_WORKER_GENERATION_ID = "60000000-0000-4000-8000-000000000002"


class SequentialHttpLiveInspectionRouteTests(unittest.TestCase):
    def test_authenticated_get_reaches_exact_custody_slot_after_bearer_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            control = _ExactHttpLiveControl(arranged)
            publication_lane = _PublicationLane()
            slot = _SequentialHttpLiveControlSlot(publication_lane)
            slot.publish_from_owner(control)
            registered_lane = _RegisteredLiveLane(slot)

            with patch.object(
                server_main,
                "_generate_http_command_authority_secret",
                return_value=_AUTHORITY_TOKEN,
            ):
                app = server_main.create_server_app(app_home=arranged.app_home)
            manager = app.state.services.sequential_agent_runs_http_endpoint._challenge_custody
            with manager._lock:
                manager._jobs[arranged.job_id] = registered_lane
            self.addCleanup(
                _remove_registered_lane,
                manager,
                arranged.job_id,
                registered_lane,
            )
            self.addCleanup(slot.close_from_owner_thread)
            client = TestClient(app)
            route = f"/api/v1/agent-runs/{arranged.job_id}"

            missing = client.get(route)
            wrong = client.get(
                route,
                headers={"Authorization": "Bearer wrong-live-inspection-authority"},
            )

            self.assertEqual(missing.status_code, 401, missing.text)
            self.assertEqual(wrong.status_code, 401, wrong.text)
            self.assertEqual(missing.headers["cache-control"], "no-store")
            self.assertEqual(wrong.headers["cache-control"], "no-store")
            self.assertEqual(registered_lane.inspect_calls, 0)

            response = client.get(
                route,
                headers={"Authorization": f"Bearer {_AUTHORITY_TOKEN}"},
            )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(registered_lane.inspect_calls, 1)
            body = response.json()
            self.assertEqual(body["classification"], "running")
            self.assertEqual(body["reason_code"], "run_in_progress")
            self.assertEqual(body["record"]["worker_custody_state"], "active_current")
            self.assertEqual(body["record"]["job_id"], arranged.job_id)
            self.assertEqual(body["record"]["run_id"], arranged.run_id)


class _PublicationLane:
    def _live_control_published(self, control: object) -> None:
        self.control = control


class _RegisteredLiveLane:
    def __init__(self, slot: _SequentialHttpLiveControlSlot) -> None:
        self._slot = slot
        self.inspect_calls = 0

    def inspect_live_run(self, **kwargs: object):
        self.inspect_calls += 1
        return self._slot.inspect_current_run(**kwargs)


class _ExactHttpLiveControl:
    def __init__(self, arranged: object) -> None:
        self.challenge_id = arranged.challenge.challenge_id
        self.job_id = arranged.job_id
        self.run_id = arranged.run_id
        self.delegation_id = arranged.delegation_id
        with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(arranged.job_id)
        if job is None:
            raise AssertionError("HTTP live inspection route fixture Job is missing")
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        self._probe = _mint_sequential_http_live_inspection_probe(
            challenge_id=self.challenge_id,
            invocation_id=arranged.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            delegation_id=self.delegation_id,
            authority_scope=arranged.authority_scope,
            host_generation_id=metadata["binding"]["host_generation_id"],
            worker_generation_id=_WORKER_GENERATION_ID,
            prior_effect_or_commit_uncertainty_recorded=False,
        )

    def inspection_probe(self) -> SequentialHttpLiveInspectionProbe:
        return self._probe

    def get_computer_operation_approval(self, **_kwargs: object) -> None:
        raise AssertionError("inspection must not query computer-operation approval")

    def decide_computer_operation_approval(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("inspection must not decide computer-operation approval")

    def cancel(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("inspection must not cancel the Run")

    def preflight_cancellation(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("inspection must not preflight cancellation")

    def request_host_shutdown(self) -> None:
        raise AssertionError("inspection must not request host shutdown")


def _remove_registered_lane(
    manager: object,
    job_id: str,
    lane: _RegisteredLiveLane,
) -> None:
    with manager._lock:
        if manager._jobs.get(job_id) is lane:
            manager._jobs.pop(job_id)


if __name__ == "__main__":
    unittest.main()
