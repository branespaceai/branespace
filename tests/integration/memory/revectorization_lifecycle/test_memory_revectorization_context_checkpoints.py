from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
import branespace.app.services.memory.revectorizations.provider.checkpoints as checkpoints
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.app.services.memory.revectorizations.execution.reacquisition import (
    _MemoryRevectorizationReacquiredProviderAttempt,
    _reacquire_memory_revectorization_provider_attempt,
)
from branespace.app.services.memory.revectorizations.provider.checkpoints import (
    _checkpoint_memory_revectorization_provider_attempt,
    _MemoryRevectorizationCheckpointUnavailable,
    _reserve_memory_revectorization_cutover,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from tests.support.memory.revectorization.start import (
    MEMORY_PLUGIN_ID,
    MEMORY_SCOPE_ID,
    SOURCE_PROVIDER_ID,
    _build_fixture,
    _cli_start,
    _insert_active_generation,
    _patched_target,
    _revoke_target_grant,
    _settings_document,
)
from tests.support.substrate.home import sqlite_storage_provider

_TRANSITION_TIME = "2026-07-18T13:00:00Z"
_RESERVATION_TIME = "2026-07-18T13:01:00Z"
_FOREIGN_PROVIDER_ID = "fixture.foreign.embedding.provider"
_FOREIGN_MODEL_ID = "fixture.foreign.embedding.model.v1"


class MemoryRevectorizationContextCheckpointTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        _insert_active_generation(self.fixture)
        with _patched_target(self.fixture):
            started = _cli_start(self.fixture)
        self.assertEqual(started.result_state, "queued")
        assert started.job_id is not None
        self.job_id = started.job_id

    def test_active_checkpoint_returns_only_exact_current_fence(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        checkpoint = self._checkpoint(attempt)

        self.assertEqual(checkpoint.job_id, self.job_id)
        self.assertEqual(
            checkpoint.job_authorization_digest,
            attempt.acquisition.authorization_record.authorization_digest,
        )
        self.assertEqual(
            checkpoint.acquisition_generation,
            attempt.acquisition.acquisition_generation,
        )
        self.assertEqual(checkpoint.memory_scope_id, MEMORY_SCOPE_ID)
        self.assertEqual(checkpoint.operation_binding_digest, attempt.binding.digest)
        self.assertEqual(
            checkpoint.desired_embedding_settings_revision,
            self.fixture.settings_revision,
        )
        self.assertEqual(
            checkpoint.target_vector_space_digest,
            self.fixture.target_binding.vector_space_digest,
        )
        self.assertIs(
            checkpoint.authorization_state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_active_checkpoint_rejects_revision_drift(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self._replace_settings()

        self._assert_checkpoint_unavailable(attempt)
        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_active_checkpoint_rejects_same_revision_selector_drift(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self._overwrite_settings_at_same_revision()

        self._assert_checkpoint_unavailable(attempt)
        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_cancel_checkpoint_remains_reconcilable_after_settings_drift(self) -> None:
        attempt = self._attempt(
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        )
        self._replace_settings()

        with patch.object(checkpoints, "_require_current_active_settings") as reader:
            checkpoint = self._checkpoint(attempt)

        reader.assert_not_called()
        self.assertIs(
            checkpoint.authorization_state,
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )
        attempt._revoke()

    def test_cutover_checkpoint_remains_reconcilable_after_settings_drift(self) -> None:
        attempt = self._attempt(
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        )

        with patch.object(
            checkpoints,
            "_require_current_active_settings",
            side_effect=AssertionError("cutover reconciliation inspected settings"),
        ) as reader:
            checkpoint = self._checkpoint(attempt)

        reader.assert_not_called()
        self.assertIs(
            checkpoint.authorization_state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )
        attempt._revoke()

    def test_newer_acquisition_generation_revokes_old_checkpoint(self) -> None:
        first = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        second = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self._assert_checkpoint_unavailable(first)
        self.assertIs(
            self._checkpoint(second).authorization_state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        first._revoke()
        second._revoke()

    def test_build_reservation_orders_target_only_checks_before_core_transaction(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        events: list[str] = []
        original_reserve = SQLiteMemoryRevectorizeJobAuthorizationStore.reserve_cutover
        original_grant = checkpoints._require_active_child_grant
        original_settings = checkpoints._require_current_active_settings

        def settings(**kwargs: Any) -> None:
            kwargs["session"].require_coherent_read()
            events.append("settings")
            return original_settings(**kwargs)

        def eligibility(**kwargs: Any):
            self.assertEqual(kwargs["provider_id"], self.fixture.target_binding.provider_id)
            self.assertNotEqual(kwargs["provider_id"], SOURCE_PROVIDER_ID)
            events.append("eligibility")
            return self.fixture.eligibility

        def binding(**kwargs: Any):
            self.assertEqual(kwargs["provider_id"], self.fixture.target_binding.provider_id)
            self.assertNotEqual(kwargs["provider_id"], SOURCE_PROVIDER_ID)
            events.append("binding")
            return self.fixture.target_binding

        def grant(**kwargs: Any) -> None:
            events.append("grant")
            return original_grant(**kwargs)

        def reserve(store: Any, **kwargs: Any):
            self.assertTrue(store._connection.in_transaction)
            events.append("reserve")
            return original_reserve(store, **kwargs)

        with (
            patch.object(
                checkpoints,
                "_inspect_memory_revectorization_target_eligibility",
                side_effect=eligibility,
            ),
            patch.object(
                checkpoints,
                "resolve_model_embedding_operation_binding",
                side_effect=binding,
            ),
            patch.object(
                checkpoints,
                "_require_active_child_grant",
                side_effect=grant,
            ),
            patch.object(
                checkpoints,
                "_require_current_active_settings",
                side_effect=settings,
            ),
            patch.object(
                SQLiteMemoryRevectorizeJobAuthorizationStore,
                "reserve_cutover",
                new=reserve,
            ),
        ):
            reserved = self._reserve(attempt)

        self.assertEqual(
            events,
            ["settings", "eligibility", "binding", "grant", "settings", "reserve"],
        )
        self.assertIs(
            reserved.authorization_state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )
        attempt._revoke()

    def test_revoked_exact_child_grant_blocks_before_cutover_store(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        _revoke_target_grant(self.fixture)

        with (
            self._patched_cutover_target(),
            patch.object(
                SQLiteMemoryRevectorizeJobAuthorizationStore,
                "reserve_cutover",
            ) as reserve,
        ):
            self._assert_reservation_unavailable(attempt)

        reserve.assert_not_called()
        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_cancel_winning_after_target_validation_blocks_cutover_at_core_barrier(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        original_grant = checkpoints._require_active_child_grant

        def grant_then_cancel(**kwargs: Any) -> None:
            original_grant(**kwargs)
            self._transition_authorization(
                MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                expected_generation=attempt.acquisition.acquisition_generation,
            )

        with (
            self._patched_cutover_target(),
            patch.object(
                checkpoints,
                "_require_active_child_grant",
                side_effect=grant_then_cancel,
            ),
            self.assertRaisesRegex(
                _MemoryRevectorizationCheckpointUnavailable,
                "^Memory revectorization checkpoint unavailable\\.$",
            ),
        ):
            self._reserve(attempt)

        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )
        attempt._revoke()

    def test_settings_selector_drift_blocks_before_target_inspection(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self._overwrite_settings_at_same_revision()

        with patch.object(
            checkpoints,
            "_inspect_memory_revectorization_target_eligibility",
        ) as eligibility:
            self._assert_reservation_unavailable(attempt)

        eligibility.assert_not_called()
        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_target_vector_drift_blocks_before_cutover_store(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        payload = dict(self.fixture.target_binding.vector_space.payload)
        payload["dimensions"] += 1
        drifted = replace(
            self.fixture.target_binding,
            vector_space=ModelEmbeddingVectorSpace.from_payload(payload),
        )

        with (
            patch.object(
                checkpoints,
                "_inspect_memory_revectorization_target_eligibility",
                return_value=self.fixture.eligibility,
            ),
            patch.object(
                checkpoints,
                "resolve_model_embedding_operation_binding",
                return_value=drifted,
            ),
            patch.object(
                SQLiteMemoryRevectorizeJobAuthorizationStore,
                "reserve_cutover",
            ) as reserve,
        ):
            self._assert_reservation_unavailable(attempt)

        reserve.assert_not_called()
        self.assertIs(
            self._authorization_state(),
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        attempt._revoke()

    def test_cutover_reconciliation_accepts_reserved_state_despite_settings_drift(self) -> None:
        attempt = self._attempt(
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        )

        with (
            self._patched_cutover_target(),
            patch.object(
                SQLiteMemoryRevectorizeJobAuthorizationStore,
                "reserve_cutover",
            ) as reserve,
            patch.object(
                checkpoints,
                "_require_current_active_settings",
                side_effect=AssertionError("cutover reconciliation inspected settings"),
            ) as reader,
        ):
            checkpoint = self._reserve(attempt)

        reserve.assert_not_called()
        reader.assert_not_called()
        self.assertIs(
            checkpoint.authorization_state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )
        attempt._revoke()

    def test_cancel_phase_cannot_request_cutover_or_inspect_target(self) -> None:
        attempt = self._attempt(
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        )

        with patch.object(
            checkpoints,
            "_inspect_memory_revectorization_target_eligibility",
        ) as eligibility:
            self._assert_reservation_unavailable(attempt)

        eligibility.assert_not_called()
        attempt._revoke()

    def _attempt(
        self,
        lane: _MemoryRevectorizationJobAcquisitionLane,
    ) -> _MemoryRevectorizationReacquiredProviderAttempt:
        self._prepare_lane(lane)
        result = _acquire_memory_revectorization_job(
            storage_provider=SQLiteConversationStorageProvider(
                database_path(self.fixture.app_home)
            ),
            app_home=self.fixture.app_home,
            job_id=self.job_id,
            lane=lane,
        )
        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        assert type(result.acquisition) is _MemoryRevectorizationJobAcquisition
        with self._patched_reacquisition_target():
            return _reacquire_memory_revectorization_provider_attempt(
                app_home=self.fixture.app_home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.fixture.mounted_runtime,
                acquisition=result.acquisition,
            )

    def _prepare_lane(self, lane: _MemoryRevectorizationJobAcquisitionLane) -> None:
        if lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
            return
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            record = store.get(self.job_id)
            assert record is not None
            if lane is _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION:
                store.transition(
                    job_id=self.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=record.acquisition_generation,
                    state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                    now=_TRANSITION_TIME,
                )
                return
            if lane is _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION:
                store.reserve_cutover(
                    job_id=self.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_acquisition_generation=record.acquisition_generation,
                    now=_TRANSITION_TIME,
                )
                return
        self.fail("unsupported acquisition lane")

    def _checkpoint(
        self,
        attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    ):
        return _checkpoint_memory_revectorization_provider_attempt(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            attempt=attempt,
        )

    def _reserve(
        self,
        attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    ):
        return _reserve_memory_revectorization_cutover(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            attempt=attempt,
            clock=lambda: checkpoints.datetime.fromisoformat(
                _RESERVATION_TIME.replace("Z", "+00:00")
            ),
        )

    def _assert_checkpoint_unavailable(
        self,
        attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    ) -> None:
        with self.assertRaisesRegex(
            _MemoryRevectorizationCheckpointUnavailable,
            "^Memory revectorization checkpoint unavailable\\.$",
        ):
            self._checkpoint(attempt)

    def _assert_reservation_unavailable(
        self,
        attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    ) -> None:
        with self.assertRaisesRegex(
            _MemoryRevectorizationCheckpointUnavailable,
            "^Memory revectorization checkpoint unavailable\\.$",
        ):
            self._reserve(attempt)

    @contextmanager
    def _patched_reacquisition_target(self):
        with (
            patch.object(
                reacquisition,
                "_inspect_memory_revectorization_target_eligibility",
                return_value=self.fixture.eligibility,
            ),
            patch.object(
                reacquisition,
                "resolve_model_embedding_operation_binding",
                return_value=self.fixture.target_binding,
            ),
        ):
            yield

    @contextmanager
    def _patched_cutover_target(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(
                    checkpoints,
                    "_inspect_memory_revectorization_target_eligibility",
                    return_value=self.fixture.eligibility,
                )
            )
            stack.enter_context(
                patch.object(
                    checkpoints,
                    "resolve_model_embedding_operation_binding",
                    return_value=self.fixture.target_binding,
                )
            )
            yield

    def _replace_settings(self) -> None:
        replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.fixture.app_home),
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            plugin_id=MEMORY_PLUGIN_ID,
            settings=_settings_document(),
            expected_revision=self._settings_revision(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=self.fixture.runtime,
        )

    def _overwrite_settings_at_same_revision(self) -> None:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLitePluginSettingsStore(connection)
            current = store.get(plugin_id=MEMORY_PLUGIN_ID)
            assert current is not None
            store.upsert(
                plugin_id=MEMORY_PLUGIN_ID,
                plugin_version=current.plugin_version,
                manifest_digest=current.manifest_digest,
                revision=current.revision,
                settings={
                    "embedding_target": {
                        "provider_id": _FOREIGN_PROVIDER_ID,
                        "model_id": _FOREIGN_MODEL_ID,
                    }
                },
            )

    def _settings_revision(self) -> str:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            current = SQLitePluginSettingsStore(connection).get(plugin_id=MEMORY_PLUGIN_ID)
        assert current is not None
        return current.revision

    def _transition_authorization(
        self,
        state: MemoryRevectorizeJobAuthorizationState,
        *,
        expected_generation: int,
    ) -> None:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            record = store.get(self.job_id)
            assert record is not None
            store.transition(
                job_id=self.job_id,
                authorization_digest=record.authorization_digest,
                expected_state=record.state,
                expected_acquisition_generation=expected_generation,
                state=state,
                now=_TRANSITION_TIME,
            )

    def _authorization_state(self) -> MemoryRevectorizeJobAuthorizationState:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            record = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(self.job_id)
        assert record is not None
        return record.state


if __name__ == "__main__":
    unittest.main()
