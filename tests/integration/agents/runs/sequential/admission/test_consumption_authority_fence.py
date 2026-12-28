from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    challenge_initialization as authority_service,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _SequentialRunConsumptionAuthoritySnapshot,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.runs.sequential.admission.test_initial_live_custody import (
    _arranged_live_bound,
    _lifecycle_counts,
    _present,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_VERSION,
)


class SequentialAgentConsumptionAuthorityFenceTests(unittest.TestCase):
    def test_authority_snapshot_is_guard_minted_and_nonempty(self) -> None:
        with self.assertRaisesRegex(TypeError, "consumption authority unavailable"):
            _SequentialRunConsumptionAuthoritySnapshot(
                _guard=object(),
                participants=(),
                grants=(),
                binding_digest="sha256:" + ("a" * 64),
                physical_resource_lock_id="sha256:" + ("b" * 64),
                owner_thread_id=get_ident(),
                storage_provider=None,
                history=None,
            )

    def test_model_grant_revoked_before_begin_invalidates_zero_lifecycle(self) -> None:
        code = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)

            def revoke(sealed: _SequentialRunConsumptionAuthoritySnapshot) -> None:
                grants = tuple(grant for grant in sealed.grants if grant.invalidation_code is code)
                self.assertEqual(len(grants), 1)
                _revoke_grant(arranged.base.app_home, grants[0].record)

            result = _present_after_seal_mutation(arranged, revoke)
            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.DENIED,
                msg=result.reason,
            )
            assert result.challenge is not None
            self.assertIs(result.challenge.invalidation_code, code)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_grant_writer_after_begin_waits_until_consumption_commit(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            verifier_entered = Event()
            writer_attempted = Event()
            writer_finished = Event()
            blocked_observed = Event()
            selected: list[object] = []
            original = authority_service._consumption_authority_drift_in_current_transaction

            def verify_then_continue(*, connection: object, sealed: object, storage=None):
                assert type(sealed) is _SequentialRunConsumptionAuthoritySnapshot
                grant = next(
                    item
                    for item in sealed.grants
                    if item.invalidation_code
                    is SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
                )
                selected.append(grant.record)
                verifier_entered.set()
                if writer_attempted.wait(timeout=5.0) and not writer_finished.is_set():
                    blocked_observed.set()
                return original(connection=connection, storage=storage, sealed=sealed)

            def revoke_after_begin() -> None:
                if not verifier_entered.wait(timeout=5.0):
                    raise AssertionError("consumption verifier did not enter")
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    connection.set_trace_callback(
                        lambda statement: (
                            writer_attempted.set() if statement == "BEGIN IMMEDIATE" else None
                        )
                    )
                    connection.execute("BEGIN IMMEDIATE")
                    _revoke_grant_on_connection(connection, selected[0])
                    connection.commit()
                writer_finished.set()

            with ThreadPoolExecutor(max_workers=1) as executor:
                writer = executor.submit(revoke_after_begin)
                with patch.object(
                    authority_service,
                    "_consumption_authority_drift_in_current_transaction",
                    side_effect=verify_then_continue,
                ):
                    result = _present(arranged)
                writer.result(timeout=5.0)

            self.assertTrue(blocked_observed.is_set())
            self.assertTrue(writer_finished.is_set())
            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            assert result.challenge is not None
            self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(count + 1 for count in before),
            )

    def test_settings_replacement_after_consumption_lock_is_post_consumption(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary), settings_revision="settings-r1") as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            settings_read_under_lock = Event()
            replacement_attempted = Event()
            from branespace.app.services.agents.runs.sequential.preparation.session import (
                initialization,
            )

            original_check = (
                initialization._invalidate_if_consumption_seal_changed_in_current_transaction
            )

            def observe_writer_check(**values):
                values["storage"].require_participants(values["scope"])
                current = original_check(**values)
                settings_read_under_lock.set()
                if not replacement_attempted.wait(timeout=5.0):
                    raise AssertionError("replacement did not contend with consumption")
                return current

            def replace_after_transactional_read() -> None:
                if not settings_read_under_lock.wait(timeout=5.0):
                    raise AssertionError("consumption did not read settings under its lock")
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    connection.set_trace_callback(
                        lambda statement: (
                            replacement_attempted.set() if statement == "BEGIN IMMEDIATE" else None
                        )
                    )
                    connection.execute("BEGIN IMMEDIATE")
                    SQLitePluginSettingsStore(connection).upsert(
                        plugin_id=AGENT_PLUGIN_ID,
                        plugin_version=AGENT_VERSION,
                        manifest_digest=arranged.worker_settings.payload["manifest_digest"],
                        revision="settings-r2",
                        settings={"fixture_mode": "post-consumption"},
                    )
                    connection.commit()

            with (
                patch.object(
                    initialization,
                    "_invalidate_if_consumption_seal_changed_in_current_transaction",
                    observe_writer_check,
                ),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                replacement = executor.submit(replace_after_transactional_read)
                result = _present(arranged)
                replacement.result(timeout=5.0)

            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            assert result.challenge is not None
            self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(count + 1 for count in before),
            )
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                current = SQLitePluginSettingsStore(connection).get(plugin_id=AGENT_PLUGIN_ID)
            assert current is not None
            self.assertEqual(current.revision, "settings-r2")


def _present_after_seal_mutation(arranged: object, mutation: object):
    original = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

    def mutate_then_initialize(**values: object):
        sealed = values.get("sealed_authority")
        if type(sealed) is not _SequentialRunConsumptionAuthoritySnapshot:
            raise AssertionError("consumption authority snapshot was not sealed")
        mutation(sealed)
        return original(**values)

    with patch.object(
        challenge_service,
        "_consume_approved_challenge_and_initialize_sequential_agent_session",
        side_effect=mutate_then_initialize,
    ):
        return _present(arranged)


def _revoke_grant(app_home: Path, record: object) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _revoke_grant_on_connection(connection, record)
        connection.commit()


def _revoke_grant_on_connection(connection: object, record: object) -> None:
    SQLiteScopedPermissionGrantStore(connection).revoke(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class,
        authority_scope_schema_id=record.authority_scope_schema_id,
        authority_scope_digest=record.authority_scope_digest,
        revoked_by="local.node.operator",
    )


if __name__ == "__main__":
    unittest.main()
