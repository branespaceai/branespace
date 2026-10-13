from __future__ import annotations

import asyncio
import inspect
import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.operator.start as start_commands
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.revectorizations.operator.start import (
    _start_memory_revectorization_from_local_http,
    preview_memory_revectorization,
    start_memory_revectorization_from_local_operator,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.revectorization.start import (
    GENERATION_PIN,
    MEMORY_PLUGIN_ID,
    MEMORY_PROVIDER_ID,
    MEMORY_SCOPE_ID,
    _authorization_row,
    _build_fixture,
    _cli_start,
    _Fixture,
    _insert_active_generation,
    _patched_target,
    _pin_read_count,
    _revoke_target_grant,
    _settings_document,
)
from tests.support.substrate.home import sqlite_storage_provider

OTHER_MEMORY_SCOPE_ID = "fixture.memory.revectorization.scope.other.v1"
HTTP_AUTHORITY_SCOPE = "fixture.local.http.verified-authority.v1"
HTTP_IDEMPOTENCY_KEY = "fixture-memory-revectorization-start"


class MemoryRevectorizationStartCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))

    def test_cloud_preview_is_read_only_and_approval_is_collection_specific(self) -> None:
        fixture = self.fixture
        binding = replace(
            fixture.target_binding,
            provider_class="cloud_api",
            data_egress_class="external_provider",
        )
        fixture = replace(
            fixture,
            target_binding=binding,
            target_scope=start_commands._target_scope_from_binding(binding),
            eligibility=replace(
                fixture.eligibility,
                provider_class="cloud_api",
                data_egress_class="external_provider",
            ),
        )
        _insert_active_generation(fixture)
        _insert_active_generation(fixture, scope_id=OTHER_MEMORY_SCOPE_ID)
        args = dict(
            home=fixture.app_home,
            mounted_runtime=fixture.mounted_runtime,
            memory_provider_id=MEMORY_PROVIDER_ID,
            memory_scope_id=MEMORY_SCOPE_ID,
            expected_settings_revision=fixture.settings_revision,
            plugin_source_roots=(fixture.source_root,),
        )
        before = _core_counts(fixture)
        with _patched_target(fixture):
            preview = preview_memory_revectorization(**args)
            denied = start_memory_revectorization_from_local_operator(**args)
            wrong_collection = start_memory_revectorization_from_local_operator(
                **(args | {"memory_scope_id": OTHER_MEMORY_SCOPE_ID}),
                approved_rebuild_digest=preview.approval_digest,
            )
            self.assertEqual(preview.result_state, "ready")
            self.assertTrue(preview.external_egress)
            self.assertEqual(denied.result_state, "consent_required")
            self.assertEqual(wrong_collection.result_state, "consent_required")
            self.assertEqual(_core_counts(fixture), before)
            approved = start_memory_revectorization_from_local_operator(
                **args,
                approved_rebuild_digest=preview.approval_digest,
            )
            self.assertEqual(approved.result_state, "queued")
            start_commands._require_active_child_grant(
                storage_provider=fixture.storage_provider,
                app_home=fixture.app_home,
                grant=start_commands._child_grant(
                    caller_plugin_id=MEMORY_PLUGIN_ID, target_scope=fixture.target_scope
                ),
                target_scope=fixture.target_scope,
            )
            refreshed = preview_memory_revectorization(**args)
            self.assertEqual(refreshed.latest_job_id, approved.job_id)
        self._assert_provider_handlers_untouched()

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

    def test_cli_queues_one_durable_job_without_command_idempotency_state(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)

        with _patched_target(fixture):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "queued")
        self.assertEqual(result.job_state, "queued")
        self.assertIsNotNone(result.job_id)
        self.assertIsNone(result.idempotency_state)
        counts = _core_counts(fixture)
        self.assertEqual(counts, (1, 1, 1, 0))
        authorization = _authorization_row(fixture, result.job_id)
        self.assertEqual(authorization["state"], "active")
        self.assertEqual(authorization["acquisition_generation"], 0)
        _assert_core_payloads_exclude(fixture, GENERATION_PIN)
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

    def test_http_completion_failure_rolls_back_reservation_job_and_authorization(
        self,
    ) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        before = _core_counts(fixture)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_complete_http_idempotency_in_current_transaction",
                side_effect=RuntimeError("injected completion failure"),
            ),
        ):
            result = _http_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertIsNone(result.job_id)
        self.assertEqual(_core_counts(fixture), before)
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_settings_and_eligibility_gates_precede_provider_option_binding(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        with (
            patch.object(
                start_commands,
                "_inspect_memory_revectorization_target_eligibility",
            ) as eligibility,
            patch.object(
                start_commands,
                "resolve_model_embedding_operation_binding",
            ) as binding,
        ):
            stale = _cli_start(
                fixture,
                expected_settings_revision="00000000-0000-4000-8000-000000000001",
            )
        self.assertEqual(stale.result_state, "revision_conflict")
        eligibility.assert_not_called()
        binding.assert_not_called()

        with (
            patch.object(
                start_commands,
                "_inspect_memory_revectorization_target_eligibility",
                side_effect=RuntimeError("ineligible"),
            ) as eligibility,
            patch.object(
                start_commands,
                "resolve_model_embedding_operation_binding",
            ) as binding,
        ):
            ineligible = _cli_start(fixture)
        self.assertEqual(ineligible.result_state, "unavailable")
        eligibility.assert_called_once()
        binding.assert_not_called()
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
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

    def test_settings_and_child_grant_drift_fail_inside_the_creation_uow(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def drift_settings(**kwargs: Any) -> None:
            original(**kwargs)
            replacement = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=MEMORY_PLUGIN_ID,
                settings=_settings_document(),
                expected_revision=fixture.settings_revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
            self.assertNotEqual(replacement.revision, fixture.settings_revision)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=drift_settings,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "revision_conflict")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self._assert_provider_handlers_untouched()

    def test_child_grant_revocation_drift_rolls_back_creation(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def revoke_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)
            _revoke_target_grant(fixture)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=revoke_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "authority_denied")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self._assert_provider_handlers_untouched()

    def test_final_resolver_drift_recheck_does_not_repeat_the_pin_read(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def drift_resolver_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)

            def replacement_resolver(_query: Any, _context: Any) -> Any:
                raise AssertionError("drifted resolver must not run")

            fixture.mounted_runtime._loading_result = replace(
                fixture.mounted_runtime.loading_result,
                memory_active_generation_pin_resolvers=tuple(
                    replace(reference, resolver=replacement_resolver)
                    if reference.provider_id == MEMORY_PROVIDER_ID
                    else reference
                    for reference in fixture.mounted_runtime.loading_result.memory_active_generation_pin_resolvers
                ),
            )

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=drift_resolver_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self.assertEqual(_pin_read_count(fixture), 1)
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

    def test_public_signature_cannot_select_origin_target_key_or_semantic_content(self) -> None:
        parameters = inspect.signature(start_memory_revectorization_from_local_operator).parameters
        for forbidden in (
            "command_origin",
            "verified_authority_scope",
            "idempotency_key",
            "target_provider_id",
            "target_model_id",
            "prompt",
            "text",
        ):
            self.assertNotIn(forbidden, parameters)
        with self.assertRaises(TypeError):
            start_memory_revectorization_from_local_operator(
                home=self.fixture.app_home,
                mounted_runtime=self.fixture.mounted_runtime,
                memory_provider_id=MEMORY_PROVIDER_ID,
                memory_scope_id=MEMORY_SCOPE_ID,
                expected_settings_revision=self.fixture.settings_revision,
                plugin_source_roots=(self.fixture.source_root,),
                prompt="semantic-content-must-not-enter-start",
            )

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


def _assert_core_payloads_exclude(fixture: _Fixture, sentinel: str) -> None:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        payloads = tuple(
            row[0]
            for row in connection.execute(
                """
                SELECT payload_json FROM jobs WHERE job_type = 'memory.revectorize.v1'
                UNION ALL
                SELECT authorization_json
                FROM memory_revectorization_job_authorizations
                UNION ALL
                SELECT payload_json FROM events
                WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
                """
            ).fetchall()
        )
    self_free = "\n".join(payloads)
    if sentinel in self_free:
        raise AssertionError("opaque generation pin entered Core persistence")


if __name__ == "__main__":
    unittest.main()
