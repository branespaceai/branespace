from __future__ import annotations

import unittest
from contextlib import closing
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
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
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
from tests.support.memory.revectorization.start import (
    MEMORY_PLUGIN_ID,
    _patched_target,
    _queue_active_generation,
    _revoke_target_grant,
    _settings_document,
    _temporary_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider

_TRANSITION_TIME = "2026-07-18T13:00:00Z"
_RESERVATION_TIME = "2026-07-18T13:01:00Z"


class MemoryRevectorizationContextCheckpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = self.enterContext(_temporary_fixture())
        self.job_id = _queue_active_generation(self, self.fixture)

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

    def test_revoked_exact_child_grant_blocks_before_cutover_store(self) -> None:
        attempt = self._attempt(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        _revoke_target_grant(self.fixture)

        with (
            _patched_target(self.fixture, module=checkpoints),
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
            _patched_target(self.fixture, module=checkpoints),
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
        with _patched_target(self.fixture, module=reacquisition):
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

    def _settings_revision(self) -> str:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            current = SQLitePluginSettingsStore(connection).get(plugin_id=MEMORY_PLUGIN_ID)
        assert current is not None
        return current.revision

    def _authorization_state(self) -> MemoryRevectorizeJobAuthorizationState:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            record = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(self.job_id)
        assert record is not None
        return record.state


if __name__ == "__main__":
    unittest.main()
