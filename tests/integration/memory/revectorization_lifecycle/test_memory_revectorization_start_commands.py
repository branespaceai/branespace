from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import closing
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.operator.start as start_commands
from branespace.app.services.memory.revectorizations.operator.start import (
    _start_memory_revectorization_from_local_http,
    preview_memory_revectorization,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from tests.support.memory.revectorization.start import (
    MEMORY_PROVIDER_ID,
    MEMORY_SCOPE_ID,
    _authorization_row,
    _cli_start,
    _Fixture,
    _insert_active_generation,
    _patched_target,
    _pin_read_count,
    _temporary_fixture,
)

OTHER_MEMORY_SCOPE_ID = "fixture.memory.revectorization.scope.other.v1"
HTTP_AUTHORITY_SCOPE = "fixture.local.http.verified-authority.v1"
HTTP_IDEMPOTENCY_KEY = "fixture-memory-revectorization-start"


class MemoryRevectorizationStartCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = self.enterContext(_temporary_fixture())

    def test_compatible_preview_creates_no_job(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture, same_as_target=True)
        before = _core_counts(fixture)
        with _patched_target(fixture):
            result = preview_memory_revectorization(
                home=fixture.app_home,
                mounted_runtime=fixture.mounted_runtime,
                memory_provider_id=MEMORY_PROVIDER_ID,
                memory_scope_id=MEMORY_SCOPE_ID,
                expected_settings_revision=fixture.settings_revision,
                plugin_source_roots=(fixture.source_root,),
            )
        self.assertEqual(result.result_state, "compatible")
        self.assertEqual(_core_counts(fixture), before)
        self._assert_provider_handlers_untouched()

    def test_http_empty_generation_creates_no_job_event_or_idempotency_row(self) -> None:
        fixture = self.fixture
        before = _core_counts(fixture)

        with _patched_target(fixture):
            result = _http_start(fixture)

        self.assertEqual(result.result_state, "no_generation")
        self.assertIsNone(result.job_id)
        self.assertEqual(_core_counts(fixture), before)
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_same_target_completes_in_one_uow_without_provider_or_model_calls(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture, same_as_target=True)

        with _patched_target(fixture):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "completed")
        self.assertEqual(result.job_state, "completed")
        self.assertIsNotNone(result.job_id)
        self.assertEqual(_core_counts(fixture), (1, 3, 1, 0))
        authorization = _authorization_row(fixture, result.job_id)
        self.assertEqual(authorization["state"], "invalidated")
        transitions = _job_event_states(fixture, result.job_id)
        self.assertEqual(transitions, ("queued", "running", "completed"))
        self._assert_provider_handlers_untouched()

    def test_http_replay_rolls_back_its_tentative_job_and_event(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        _insert_active_generation(fixture, scope_id=OTHER_MEMORY_SCOPE_ID)

        with _patched_target(fixture):
            first = _http_start(fixture)
            after_first = _core_counts(fixture)
            replay = _http_start(fixture)
            conflict = _http_start(
                fixture,
                memory_scope_id=OTHER_MEMORY_SCOPE_ID,
            )

        self.assertEqual(first.result_state, "queued")
        self.assertEqual(replay.result_state, "duplicate_completed")
        self.assertEqual(replay.job_id, first.job_id)
        self.assertEqual(conflict.result_state, "idempotency_conflict")
        self.assertIsNone(conflict.job_id)
        self.assertEqual(_core_counts(fixture), after_first)
        self.assertEqual(after_first, (1, 1, 1, 1))
        self.assertEqual(_pin_read_count(fixture), 3)
        self._assert_provider_handlers_untouched()

    def test_one_live_build_conflict_rolls_back_the_competing_job_and_event(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)

        with _patched_target(fixture):
            first = _cli_start(fixture)
            after_first = _core_counts(fixture)
            competing = _cli_start(fixture)

        self.assertEqual(first.result_state, "queued")
        self.assertEqual(competing.result_state, "conflict")
        self.assertIsNone(competing.job_id)
        self.assertEqual(_core_counts(fixture), after_first)
        self.assertEqual(after_first, (1, 1, 1, 0))
        self._assert_provider_handlers_untouched()

    def test_final_stopped_runtime_recheck_leaves_no_durable_command_state(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def stop_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)
            asyncio.run(fixture.mounted_runtime.stop())

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=stop_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def _assert_provider_handlers_untouched(self) -> None:
        self.assertFalse(self.fixture.memory_handler_log.exists())
        self.assertFalse(self.fixture.model_handler_log.exists())


def _http_start(
    fixture: _Fixture,
    *,
    memory_scope_id: str = MEMORY_SCOPE_ID,
):
    return _start_memory_revectorization_from_local_http(
        home=fixture.app_home,
        mounted_runtime=fixture.mounted_runtime,
        memory_provider_id=MEMORY_PROVIDER_ID,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=fixture.settings_revision,
        plugin_source_roots=(fixture.source_root,),
        verified_authority_scope=HTTP_AUTHORITY_SCOPE,
        idempotency_key=HTTP_IDEMPOTENCY_KEY,
        actor_id="fixture.local.http",
    )


def _core_counts(fixture: _Fixture) -> tuple[int, int, int, int]:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        jobs = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_type = 'memory.revectorize.v1'"
        ).fetchone()[0]
        events = connection.execute(
            """
            SELECT COUNT(*) FROM events
            WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
            """
        ).fetchone()[0]
        authorizations = connection.execute(
            "SELECT COUNT(*) FROM memory_revectorization_job_authorizations"
        ).fetchone()[0]
        idempotency = connection.execute(
            """
            SELECT COUNT(*) FROM command_idempotency
            WHERE command_name = 'kernel.memory_revectorizations.start'
            """
        ).fetchone()[0]
    return jobs, events, authorizations, idempotency


def _job_event_states(fixture: _Fixture, job_id: str | None) -> tuple[str, ...]:
    assert job_id is not None
    states: list[str] = []
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        rows = connection.execute(
            """
            SELECT event_type, payload_json FROM events
            WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
            ORDER BY sequence
            """
        ).fetchall()
    for row in rows:
        payload = json.loads(row["payload_json"])
        if payload["job_id"] != job_id:
            continue
        states.append(
            payload["state"] if row["event_type"] == "kernel.job.created" else payload["to_state"]
        )
    return tuple(states)


if __name__ == "__main__":
    unittest.main()
