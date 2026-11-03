from __future__ import annotations

import pickle
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.sequential.preparation.initial import challenge as service
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as challenge_persistence,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
    _FixturePreparedSequentialRunInitialChallenge,
    _prepare_local_cli_sequential_run_initial_challenge_for_test_fixture,
    _present_and_initialize_local_cli_sequential_run_for_test_fixture,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    _consume_approved_challenge_for_test_fixture as _fixture_challenge_initializer,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceUnavailableError,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    TRUSTED_SEQUENTIAL_RUN_WARNING,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    initialization as session_service,
)
from branespace.data_layer.sqlite.agents.challenges.store import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunApprovalDecision,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeTokenCustody,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    approve_sequential_run_challenge,
    build_sequential_run_prepare_result,
    new_sequential_run_challenge_packet,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengeCompareAndSetError,
)
from branespace.kernel.ports.computer.computer_executions import (
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationState,
    ComputerExecutionPersistenceError,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _computer_profile,
)
from tests.support.computer.persistence.sqlite import (
    _prepared_challenge as _prepared_direct_challenge,
)
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_GOAL = "PRIVATE_GOAL_SENTINEL_7c9f4b"
_CWD = "/tmp/private-cwd-sentinel-7c9f4b"
_ISSUED = "2026-08-01T12:00:00Z"
_EXPIRES = "2026-08-01T12:05:00Z"
_AFTER_APPROVAL = "2026-08-01T12:00:02Z"


class SequentialAgentInitialChallengeTests(unittest.TestCase):
    def test_consumed_fixture_claim_borrows_the_callers_retained_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            result = _approve_and_present(fixture)
            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            claim = result.session_custody.claim_for_worker_launch()
            self.assertIs(claim._storage_provider, fixture.storage_provider)
            with fixture.storage_provider.session(readonly=True) as session:
                self.assertEqual(session.runtime.get_job(claim.job.id), claim.job)
            resources.close()
            with self.assertRaises(CoreStorageUnavailable), fixture.storage_provider.session():
                self.fail("A released fixture owner admitted another session")

    def test_direct_prepare_atomically_replaces_sequential_prepared_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            sequential = fixture.prepared.challenge
            assert sequential is not None
            candidate = _direct_candidate(sequential, value=7_001, issued_at=_AFTER_APPROVAL)

            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
                sequential_store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    result = direct.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=_AFTER_APPROVAL,
                    )
                replaced = sequential_store.get(sequential.challenge_id)

            self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
            self.assertEqual(result.challenge, candidate)
            assert replaced is not None
            self.assertIs(replaced.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertIs(
                replaced.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.REPLACED,
            )

    def test_direct_prepare_refuses_sequential_approved_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            sequential = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert sequential is not None and custody is not None
            prepare_result = custody.prepare_result
            approved = approve_sequential_run_challenge(
                sequential,
                prepare_result=prepare_result,
                decision=SequentialRunApprovalDecision(
                    challenge_packet=prepare_result.challenge_packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                ),
                approval_phrase=sequential_run_cli_approval_phrase(prepare_result.plan_commitment),
                transitioned_at="2026-08-01T12:00:01Z",
            )
            candidate = _direct_candidate(sequential, value=7_002, issued_at=_AFTER_APPROVAL)

            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                sequential_store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
                with transactions.transaction() as scope:
                    sequential_store.compare_and_set(
                        scope=scope,
                        expected=sequential,
                        replacement=approved,
                    )
                with transactions.transaction() as scope:
                    result = direct.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=_AFTER_APPROVAL,
                    )
                readback = sequential_store.get(sequential.challenge_id)

            self.assertIs(result.state, ComputerChallengePreparationState.APPROVED_EXISTS)
            self.assertIsNone(result.challenge)
            self.assertEqual(readback, approved)

    def test_direct_prepare_honors_mixed_global_active_ceiling(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
                with transactions.transaction() as scope:
                    for index in range(COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES - 1):
                        result = direct.prepare_challenge(
                            scope=scope,
                            challenge=_prepared_direct_challenge(
                                8_000 + index,
                                issued_at=_ISSUED,
                            ),
                            now=_ISSUED,
                        )
                        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
                    blocked_candidate = _prepared_direct_challenge(
                        9_000,
                        issued_at=_ISSUED,
                    )
                    blocked = direct.prepare_challenge(
                        scope=scope,
                        challenge=blocked_candidate,
                        now=_ISSUED,
                    )
                active = connection.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM computer_supervised_challenges
                            WHERE state IN ('prepared', 'approved'))
                        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                            WHERE state IN ('prepared', 'approved'))
                    """
                ).fetchone()[0]

                with transactions.transaction():
                    connection.execute(
                        "DROP TRIGGER computer_supervised_challenges_cross_profile_insert"
                    )
                    direct._insert_challenge(  # noqa: SLF001 - corrupt-state conformance fixture
                        _prepared_direct_challenge(9_001, issued_at=_ISSUED)
                    )
                with (
                    self.assertRaisesRegex(
                        ComputerExecutionPersistenceError,
                        "cardinality",
                    ),
                    transactions.transaction() as scope,
                ):
                    direct.prepare_challenge(
                        scope=scope,
                        challenge=_prepared_direct_challenge(
                            9_002,
                            issued_at=_EXPIRES,
                        ),
                        now=_EXPIRES,
                    )
                corrupt_active = connection.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM computer_supervised_challenges
                            WHERE state IN ('prepared', 'approved'))
                        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                            WHERE state IN ('prepared', 'approved'))
                    """
                ).fetchone()[0]
                expired = connection.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM computer_supervised_challenges
                            WHERE state = 'expired')
                        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                            WHERE state = 'expired')
                    """
                ).fetchone()[0]

            self.assertIs(blocked.state, ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED)
            self.assertIsNone(blocked.challenge)
            self.assertEqual(active, COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES)
            self.assertEqual(corrupt_active, COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES + 1)
            self.assertEqual(expired, 0)

    def test_direct_prepare_expires_stale_sequential_before_tuple_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            sequential = fixture.prepared.challenge
            assert sequential is not None
            candidate = _direct_candidate(sequential, value=7_003, issued_at=_EXPIRES)

            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
                sequential_store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    result = direct.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=_EXPIRES,
                    )
                expired = sequential_store.get(sequential.challenge_id)

            self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
            assert expired is not None
            self.assertIs(expired.state, SequentialRunSupervisedChallengeState.EXPIRED)
            self.assertIs(
                expired.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.EXPIRED,
            )

    def test_wrong_phrase_invalidates_without_any_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _Terminal(fixture.app_home, approve=False)

            with (
                patch.object(
                    service,
                    "_current_utc_timestamp",
                    side_effect=(
                        "2026-08-01T12:00:01Z",
                        "2026-08-01T12:00:02Z",
                    ),
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                    return_value=terminal,
                ),
            ):
                result = _present(fixture)

            self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
            assert result.challenge is not None
            self.assertIs(
                result.challenge.state,
                SequentialRunSupervisedChallengeState.INVALIDATED,
            )
            self.assertEqual(
                result.challenge.payload["invalidation_code"],
                "presenter_denied",
            )
            self.assertIsNone(result.session_custody)
            self.assertIsNone(result.token_claim)
            _assert_no_lifecycle(self, fixture.app_home)
            self.assertEqual(terminal.calls, 1)

    def test_expiry_and_unavailable_terminal_never_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            expired = _prepared_fixture(Path(tmpdir) / "expired", resources=resources)
            with (
                patch.object(
                    service,
                    "_current_utc_timestamp",
                    return_value=_EXPIRES,
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal"
                ) as open_terminal,
            ):
                expiry_result = _present(expired, transaction_time=_EXPIRES)
            self.assertIs(
                expiry_result.state,
                SequentialRunInitialChallengeState.EXPIRED,
            )
            open_terminal.assert_not_called()
            _assert_no_lifecycle(self, expired.app_home)

            unavailable = _prepared_fixture(Path(tmpdir) / "unavailable", resources=resources)
            with (
                patch.object(
                    service,
                    "_current_utc_timestamp",
                    return_value="2026-08-01T12:00:01Z",
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                    side_effect=ComputerExecutionControllingTerminalUnavailableError(),
                ),
            ):
                unavailable_result = _present(unavailable)
            self.assertIs(
                unavailable_result.state,
                SequentialRunInitialChallengeState.UNAVAILABLE,
            )
            readback = read_durable_sequential_run_challenge(
                app_home=unavailable.app_home,
                challenge_id=unavailable.prepared.challenge.challenge_id,
            )
            assert readback is not None
            self.assertIs(
                readback.state,
                SequentialRunSupervisedChallengeState.PREPARED,
            )
            _assert_no_lifecycle(self, unavailable.app_home)

    def test_exact_phrase_is_one_atomic_consumption_and_one_use_custody(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _Terminal(fixture.app_home, approve=True)
            launch_fence_observations: list[str] = []

            def launch_fence(**values: object):
                with closing(
                    connect_existing_database(database_path(fixture.app_home))
                ) as connection:
                    state = connection.execute(
                        """
                        SELECT state
                        FROM agent_run_sequential_supervised_challenges
                        WHERE challenge_id = ?
                        """,
                        (fixture.prepared.challenge.challenge_id,),
                    ).fetchone()[0]
                    counts = _lifecycle_counts(connection)
                self.assertEqual(counts, (0, 0, 0, 0))
                launch_fence_observations.append(state)
                return _fixture_challenge_initializer(**values)

            with (
                patch.object(
                    service,
                    "_current_utc_timestamp",
                    side_effect=(
                        "2026-08-01T12:00:01Z",
                        "2026-08-01T12:00:02Z",
                        "2026-08-01T12:00:03Z",
                    ),
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                    return_value=terminal,
                ),
                patch.object(
                    service,
                    "_consume_approved_challenge_for_test_fixture",
                    side_effect=launch_fence,
                ),
            ):
                result = _present(fixture)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.INITIALIZED,
            )
            self.assertEqual(launch_fence_observations, ["approved"])
            self.assertEqual(terminal.calls, 1)
            assert result.challenge is not None
            assert result.session_custody is not None
            assert result.token_claim is not None
            self.assertEqual(result.token_claim.challenge_token_transport_value, _TOKEN)
            claim = result.session_custody.claim_for_worker_launch()
            self.assertEqual(claim.job.id, result.challenge.payload["job_id"])
            self.assertEqual(claim.run.id, result.challenge.payload["run_id"])
            self.assertEqual(
                claim.delegation.delegation_id,
                result.challenge.payload["delegation_id"],
            )

            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                self.assertEqual(_lifecycle_counts(connection), (1, 1, 1, 0))

            replay = _present(fixture)
            self.assertIs(replay.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                self.assertEqual(_lifecycle_counts(connection), (1, 1, 1, 0))

    def test_consumption_cas_loss_rolls_back_lifecycle_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            original_cas = SQLiteSequentialRunChallengeStore.compare_and_set

            def fail_consumption(
                store: SQLiteSequentialRunChallengeStore,
                **values: object,
            ):
                expected = values["expected"]
                if expected.state is SequentialRunSupervisedChallengeState.APPROVED:
                    raise SequentialRunChallengeCompareAndSetError("lost")
                return original_cas(store, **values)

            with (
                patch.object(
                    service,
                    "_current_utc_timestamp",
                    side_effect=(
                        "2026-08-01T12:00:01Z",
                        "2026-08-01T12:00:02Z",
                        "2026-08-01T12:00:03Z",
                    ),
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                    return_value=_Terminal(fixture.app_home, approve=True),
                ),
                patch.object(
                    SQLiteSequentialRunChallengeStore,
                    "compare_and_set",
                    new=fail_consumption,
                ),
            ):
                result = _present(fixture)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.UNAVAILABLE,
            )
            readback = read_durable_sequential_run_challenge(
                app_home=fixture.app_home,
                challenge_id=fixture.prepared.challenge.challenge_id,
            )
            assert readback is not None
            self.assertIs(
                readback.state,
                SequentialRunSupervisedChallengeState.APPROVED,
            )
            _assert_no_lifecycle(self, fixture.app_home)

    def test_consumed_row_read_failure_after_initialization_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            production_read = service.read_durable_sequential_run_challenge
            call_count = 0

            def fail_post_commit_read(**values: object):
                nonlocal call_count
                call_count += 1
                if call_count == 2:
                    raise SequentialRunInitialChallengePersistenceUnavailableError()
                return production_read(**values)

            with patch.object(
                service,
                "read_durable_sequential_run_challenge",
                side_effect=fail_post_commit_read,
            ):
                result = _approve_and_present(fixture)

            self._assert_committed_uncertainty(fixture, result)

    def test_consumed_row_mismatch_after_initialization_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            production_read = service.read_durable_sequential_run_challenge
            call_count = 0

            def mismatch_post_commit_read(**values: object):
                nonlocal call_count
                call_count += 1
                if call_count == 2:
                    consumed = production_read(**values)
                    assert consumed is not None
                    mismatched = dict(consumed.payload)
                    mismatched["job_id"] = "00000000-0000-4000-8000-000000009999"
                    return SequentialRunSupervisedChallenge(mismatched)
                return production_read(**values)

            with patch.object(
                service,
                "read_durable_sequential_run_challenge",
                side_effect=mismatch_post_commit_read,
            ):
                result = _approve_and_present(fixture)

            self._assert_committed_uncertainty(fixture, result)

    def test_token_claim_failure_after_initialization_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            with patch.object(
                SequentialRunChallengeTokenCustody,
                "claim_consumed",
                side_effect=RuntimeError("injected token claim failure"),
            ):
                result = _approve_and_present(fixture)

            self._assert_committed_uncertainty(fixture, result)

    def _assert_committed_uncertainty(
        self,
        fixture: _Fixture,
        result: SequentialRunInitialChallengeResult,
    ) -> None:
        self.assertIs(result.state, SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        self.assertIsNone(result.session_custody)
        self.assertIsNone(result.token_claim)
        with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
            self.assertEqual(_lifecycle_counts(connection), (1, 1, 1, 0))
        consumed = read_durable_sequential_run_challenge(
            app_home=fixture.app_home,
            challenge_id=fixture.prepared.challenge.challenge_id,
        )
        assert consumed is not None
        self.assertIs(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)

        retry = _present(fixture)
        self.assertIs(retry.state, SequentialRunInitialChallengeState.ALREADY_DECIDED)
        with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
            self.assertEqual(_lifecycle_counts(connection), (1, 1, 1, 0))

    def test_preparation_is_content_free_and_restart_metadata_cannot_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            prepared = fixture.prepared
            self.assertIs(
                prepared.state,
                SequentialRunInitialChallengePreparationState.PREPARED,
            )
            assert prepared.challenge is not None
            assert prepared.token_custody is not None
            with self.assertRaises(TypeError):
                pickle.dumps(prepared.token_custody)

            raw_database = database_path(fixture.app_home).read_bytes()
            for forbidden in (_TOKEN, _GOAL, _CWD):
                self.assertNotIn(forbidden.encode("utf-8"), raw_database)
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(agent_run_sequential_supervised_challenges)"
                    )
                }
                event_count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            self.assertTrue(
                {
                    "challenge_token",
                    "request",
                    "computer_cwd",
                    "computer_predicates",
                    "plan",
                }.isdisjoint(columns)
            )
            self.assertEqual(event_count, 6)
            _assert_no_lifecycle(self, fixture.app_home)

            restarted_row = read_durable_sequential_run_challenge(
                app_home=fixture.app_home,
                challenge_id=prepared.challenge.challenge_id,
            )
            assert restarted_row is not None
            with self.assertRaises(TypeError):
                _FixturePreparedSequentialRunInitialChallenge(
                    state=SequentialRunInitialChallengePreparationState.PREPARED,
                    reason="restart",
                    challenge=restarted_row,
                    token_custody=None,
                )
            unavailable = _present_and_initialize_local_cli_sequential_run_for_test_fixture(
                app_home=fixture.app_home,
                prepared=restarted_row,  # type: ignore[arg-type]
                binding=fixture.binding,
                computer_policy=fixture.policy,
                computer_limits=fixture.limits,
                storage_provider=fixture.storage_provider,
            )
            self.assertIs(
                unavailable.state,
                SequentialRunInitialChallengeState.UNAVAILABLE,
            )
            _assert_no_lifecycle(self, fixture.app_home)


class _Fixture:
    def __init__(
        self,
        *,
        app_home: Path,
        binding: SequentialAgentRunBinding,
        policy: object,
        limits: object,
        prepared: _FixturePreparedSequentialRunInitialChallenge,
        storage_provider,
    ) -> None:
        self.app_home = app_home
        self.binding = binding
        self.policy = policy
        self.limits = limits
        self.prepared = prepared
        self.storage_provider = storage_provider


class _Terminal:
    def __init__(self, app_home: Path, *, approve: bool) -> None:
        self._app_home = app_home
        self._approve = approve
        self.calls = 0

    def __enter__(self) -> _Terminal:
        return self

    def __exit__(self, *values: object) -> None:
        del values

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.calls += 1
        with closing(connect_existing_database(database_path(self._app_home))) as connection:
            counts = _lifecycle_counts(connection)
        if counts != (0, 0, 0, 0):
            raise AssertionError("presenter observed a premature lifecycle.")
        if TRUSTED_SEQUENTIAL_RUN_WARNING.encode("ascii") not in display_bytes:
            raise AssertionError("presenter warning is missing.")
        if b"Memory: disabled" not in display_bytes:
            raise AssertionError("disabled Memory disclosure is missing.")
        if _GOAL.encode("ascii") not in display_bytes:
            raise AssertionError("goal block is missing from the display.")
        if _TOKEN.encode("ascii") in display_bytes or b"challenge_token" in display_bytes:
            raise AssertionError("challenge token leaked into the display.")
        if not expected_phrase.startswith(b"run ") or len(expected_phrase) != 20:
            raise AssertionError("approval phrase is not exact.")
        return self._approve


def _prepared_fixture(tmpdir: Path, *, resources: ExitStack) -> _Fixture:
    app_home = tmpdir / ".branespace"
    initialize_selected_core(app_home)
    selected = resources.enter_context(select_core_storage(app_home))
    descriptor = _descriptor(resource_reference="00000000-0000-4000-8000-000000000004")
    binding_payload = dict(_binding().payload)
    computer = dict(binding_payload["computer_binding"])
    computer["resource_descriptor_revision"] = descriptor.descriptor_revision
    computer["resource_descriptor_digest"] = descriptor.descriptor_digest
    binding_payload["computer_binding"] = computer
    binding = SequentialAgentRunBinding(binding_payload)
    policy, limits = _computer_profile()
    authority_scope = f"app_home:{app_home}"
    prepare_request = SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "agent_provider_id": binding.payload["agent_provider_id"],
            "model_provider_id": binding.payload["model_provider_id"],
            "model_id": binding.payload["model_id"],
            "presenter_session_id": None,
            "memory_mode": "disabled",
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": computer["resource_reference"],
            "computer_cwd": _CWD,
            "computer_predicates": _predicates(),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "request": _request(),
        }
    )
    packet = new_sequential_run_challenge_packet(
        challenge_id="00000000-0000-4000-8000-000000000101",
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "challenge_id": packet.challenge_id,
            "invocation_id": "00000000-0000-4000-8000-000000000102",
            "host_generation_id": binding.payload["host_generation_id"],
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "actor_id": "local.node.operator",
            "authority_scope": authority_scope,
            "presenter_id": policy.payload["presenter_id"],
            "approval_method": policy.payload["approval_method"],
            "warning_id": policy.payload["warning_id"],
            "presenter_nonce": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "presenter_session_id": None,
            "agent_worker_trust_class": "trusted_local_plugin",
            "agent_worker_containment": "none",
            "agent_provider_id": binding.payload["agent_provider_id"],
            "agent_provider_plugin_id": binding.payload["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": binding.payload["agent_runtime_artifact_revision"],
            "model_provider_id": binding.payload["model_provider_id"],
            "model_provider_plugin_id": binding.payload["model_provider_plugin_id"],
            "model_id": binding.payload["model_id"],
            "model_provider_class": "cloud_api",
            "model_data_egress_class": "external_provider",
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": computer["resource_reference"],
            "resource_descriptor_digest": descriptor.descriptor_digest,
            "principal_class": "current_user",
            "computer_cwd": _CWD,
            "computer_predicates": _predicates(),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "concurrency": 1,
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": policy.digest,
            "limits_digest": limits.digest,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "issued_at": _ISSUED,
            "challenge_expires_at": _EXPIRES,
            "request_schema_id": "agent.run.request.v1",
            "request": _request(),
        }
    )
    with patch.object(
        challenge_persistence,
        "_transaction_utc_timestamp",
        return_value=_ISSUED,
    ):
        prepared = _prepare_local_cli_sequential_run_initial_challenge_for_test_fixture(
            app_home=app_home,
            authority_scope=authority_scope,
            prepare_result=build_sequential_run_prepare_result(packet, plan),
            binding=binding,
            computer_policy=policy,
            computer_limits=limits,
            now=_ISSUED,
        )
    if prepared.state is not SequentialRunInitialChallengePreparationState.PREPARED:
        raise AssertionError(f"fixture preparation failed: {prepared.state.value}")
    return _Fixture(
        app_home=app_home,
        binding=binding,
        policy=policy,
        limits=limits,
        prepared=prepared,
        storage_provider=selected.conversation_storage(),
    )


def _present(
    fixture: _Fixture,
    *,
    transaction_time: str = _AFTER_APPROVAL,
):
    with (
        patch.object(
            challenge_persistence,
            "_transaction_utc_timestamp",
            return_value=transaction_time,
        ),
        patch.object(
            session_service,
            "_transaction_utc_timestamp",
            return_value="2026-08-01T12:00:03Z",
        ),
    ):
        return _present_and_initialize_local_cli_sequential_run_for_test_fixture(
            app_home=fixture.app_home,
            prepared=fixture.prepared,
            binding=fixture.binding,
            computer_policy=fixture.policy,
            computer_limits=fixture.limits,
            storage_provider=fixture.storage_provider,
        )


def _approve_and_present(fixture: _Fixture) -> SequentialRunInitialChallengeResult:
    with (
        patch.object(
            service,
            "_current_utc_timestamp",
            side_effect=(
                "2026-08-01T12:00:01Z",
                "2026-08-01T12:00:02Z",
                "2026-08-01T12:00:03Z",
            ),
        ),
        patch(
            "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
            return_value=_Terminal(fixture.app_home, approve=True),
        ),
    ):
        return _present(fixture)


def _direct_candidate(
    sequential: SequentialRunSupervisedChallenge,
    *,
    value: int,
    issued_at: str,
):
    challenge = _prepared_direct_challenge(value, issued_at=issued_at)
    return replace(
        challenge,
        authority_scope=sequential.payload["authority_scope"],
        physical_resource_lock_id=sequential.payload["physical_resource_lock_id"],
    )


def _predicates() -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": _GOAL}],
    }


def _lifecycle_counts(connection: object) -> tuple[int, int, int, int]:
    return tuple(
        connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in (
            "jobs",
            "runs",
            "agent_run_sequential_delegations",
            "moves",
        )
    )


def _assert_no_lifecycle(test: unittest.TestCase, app_home: Path) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        test.assertEqual(_lifecycle_counts(connection), (0, 0, 0, 0))
        test.assertEqual(
            tuple(
                row[0]
                for row in connection.execute("SELECT event_type FROM events ORDER BY sequence")
            ),
            (
                "kernel.brane.created",
                "kernel.storage.initialized.v1",
                "kernel.brane.created",
                "kernel.brane.created",
                "kernel.relation.created",
                "kernel.identity.local_initialized.v1",
            ),
        )


if __name__ == "__main__":
    unittest.main()
