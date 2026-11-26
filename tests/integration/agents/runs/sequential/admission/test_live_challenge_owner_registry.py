from __future__ import annotations

import base64
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
    _prepare_local_cli_sequential_run_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    apply_cli_sequential_run_challenge_decision,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    SequentialAgentSessionInitializationResult,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_direct_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
    release_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)
from branespace.app.services.computer_executions.direct.commands import (
    DirectSupervisedComputerExecutionService,
)
from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerChallengePresenterDecisionState,
    apply_presenter_decision,
    read_durable_challenge,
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
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
)
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _direct_candidate,
)
from tests.integration.agents.runs.sequential.admission.test_initial_live_custody import (
    _arranged_live_bound,
    _present,
)


class _RecordingLiveOwner:
    def __init__(self) -> None:
        self.revoke_count = 0

    def _revoke_for_live_challenge_registry(self) -> None:
        self.revoke_count += 1


class SequentialAgentLiveChallengeOwnerRegistryTests(unittest.TestCase):
    def test_exact_live_identity_read_uses_captured_history_and_rejects_another_pin(self):
        from dataclasses import replace

        from branespace.app.services.computer_executions.custody import live_challenge_owners
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from tests.support.agents.performance.timer import StageTimer

        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            challenge = arranged.prepared.challenge
            publication = arranged.base.mounted_runtime.loading_result._publication_metadata
            key = live_challenge_owners._key(
                app_home=arranged.base.app_home,
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
            )
            timer = StageTimer()
            timer.watch(SQLiteHistoryStore._heads, kind="count", label="history_heads")
            with timer:
                identity = live_challenge_owners._durable_active_identity(
                    key,
                    storage_provider=publication.storage_provider,
                    expected_history=publication.history,
                )
            self.assertEqual(identity, ("sequential", challenge.challenge_id))
            self.assertEqual(
                sum(
                    row["calls"]
                    for row in timer.snapshot()["calls"]
                    if row["boundary"] == "history_heads"
                ),
                0,
            )
            foreign = replace(
                publication.history,
                identity=replace(publication.history.identity, store_id=str(uuid4())),
            )
            with self.assertRaises(CoreStorageUnavailable):
                live_challenge_owners._durable_active_identity(
                    key,
                    storage_provider=publication.storage_provider,
                    expected_history=foreign,
                )

    def test_absent_process_owner_needs_no_durable_reconciliation_read(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch(
                "branespace.app.services.computer_executions.custody.live_challenge_owners._durable_active_identity",
                side_effect=AssertionError("no live owner to reconcile"),
            ),
        ):
            reconcile_live_computer_challenge_owner(
                app_home=Path(temporary),
                authority_scope="app_home:fixture",
                physical_resource_lock_id="sha256:" + "a" * 64,
            )

    def test_abandoned_live_challenge_revokes_and_unregisters_exact_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
            patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.currentness._inspect_sequential_agent_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            ),
        ):
            result = _present(arranged)
            self.assertIs(result.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

            challenge = arranged.prepared.challenge
            replacement_owner = _RecordingLiveOwner()
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                challenge_id=challenge.challenge_id,
                expires_at=challenge.payload["expires_at"],
                owner=replacement_owner,
                utc_clock=_fixed_utc_clock(challenge.payload["issued_at"]),
            )
            _revoke(arranged.base.app_home, challenge, profile="sequential")
            self.assertEqual(replacement_owner.revoke_count, 1)

    def test_confirmed_sequential_replacement_revokes_exact_prior_live_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            first = arranged.prepared.challenge
            replacement = _sequential_replacement(first)

            result = _prepare_sequential(arranged.base.app_home, replacement)
            self.assertIs(result.state, SequentialRunChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=first.payload["authority_scope"],
                physical_resource_lock_id=first.payload["physical_resource_lock_id"],
            )

            replaced = read_durable_sequential_run_challenge(
                app_home=arranged.base.app_home,
                challenge_id=first.challenge_id,
            )
            assert replaced is not None
            self.assertIs(replaced.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertIs(
                replaced.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.REPLACED,
            )
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
            self.assertTrue(arranged.base.computer_resource._used)  # noqa: SLF001

            owner = _RecordingLiveOwner()
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=(replacement.payload["physical_resource_lock_id"]),
                challenge_id=replacement.challenge_id,
                expires_at=replacement.payload["expires_at"],
                owner=owner,
                utc_clock=_fixed_utc_clock(replacement.payload["issued_at"]),
            )
            _revoke(arranged.base.app_home, replacement, profile="sequential")
            self.assertEqual(owner.revoke_count, 1)

    def test_cross_profile_replacements_revoke_both_live_owner_shapes(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            sequential = arranged.prepared.challenge
            direct = _direct_candidate(
                sequential,
                value=31_001,
                issued_at=sequential.payload["issued_at"],
            )
            direct_result = _prepare_direct(arranged.base.app_home, direct)
            self.assertIs(direct_result.state, ComputerChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=sequential.payload["authority_scope"],
                physical_resource_lock_id=(sequential.payload["physical_resource_lock_id"]),
            )
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001

            catalog = arranged.base.mounted_runtime.computer_resources
            direct_preparation = catalog.prepare_resource_for_challenge(
                resource_reference=arranged.binding.computer_binding["resource_reference"],
                durable_quarantined_physical_resource_lock_ids=(),
            )
            register_direct_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.base.mounted_runtime.loading_result
                ),
                authority_scope=direct.authority_scope,
                physical_resource_lock_id=direct.physical_resource_lock_id,
                challenge_id=direct.challenge_id,
                expires_at=direct.expires_at,
                utc_clock=_fixed_utc_clock(direct.issued_at),
                catalog=catalog,
                preparation=direct_preparation,
            )
            self.assertEqual(
                object.__getattribute__(direct_preparation, "_state"),
                "ready",
            )

            replacement = _sequential_replacement(sequential)
            sequential_result = _prepare_sequential(
                arranged.base.app_home,
                replacement,
            )
            self.assertIs(
                sequential_result.state,
                SequentialRunChallengePreparationState.PREPARED,
            )
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=(replacement.payload["physical_resource_lock_id"]),
            )
            self.assertEqual(
                object.__getattribute__(direct_preparation, "_state"),
                "invalidated",
            )

            owner = _RecordingLiveOwner()
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=(replacement.payload["physical_resource_lock_id"]),
                challenge_id=replacement.challenge_id,
                expires_at=replacement.payload["expires_at"],
                owner=owner,
                utc_clock=_fixed_utc_clock(replacement.payload["issued_at"]),
            )
            _revoke(arranged.base.app_home, replacement, profile="sequential")
            self.assertEqual(owner.revoke_count, 1)

    def test_approved_owner_survives_refused_replacement(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                return_value=arranged.accessed_at,
            ):
                approved = apply_cli_sequential_run_challenge_decision(
                    app_home=arranged.base.app_home,
                    expected=original,
                    prepare_result=arranged.prepare_result,
                    approval_phrase=sequential_run_cli_approval_phrase(
                        arranged.prepare_result.plan_commitment
                    ),
                    transitioned_at=arranged.accessed_at,
                )
            candidate = _sequential_replacement(original)
            result = _prepare_sequential(
                arranged.base.app_home,
                candidate,
                now=arranged.approved_at,
            )
            self.assertIs(
                result.state,
                SequentialRunChallengePreparationState.APPROVED_EXISTS,
            )
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=original.payload["authority_scope"],
                physical_resource_lock_id=original.payload["physical_resource_lock_id"],
            )
            self.assertEqual(arranged.currentness._state, "ready")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "ready")  # noqa: SLF001
            self.assertFalse(arranged.base.computer_resource._used)  # noqa: SLF001
            self.assertEqual(
                read_durable_sequential_run_challenge(
                    app_home=arranged.base.app_home,
                    challenge_id=original.challenge_id,
                ),
                approved,
            )
            _revoke(arranged.base.app_home, original, profile="sequential")

    def test_real_direct_refusal_preserves_approved_sequential_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                return_value=arranged.accessed_at,
            ):
                approved = apply_cli_sequential_run_challenge_decision(
                    app_home=arranged.base.app_home,
                    expected=original,
                    prepare_result=arranged.prepare_result,
                    approval_phrase=sequential_run_cli_approval_phrase(
                        arranged.prepare_result.plan_commitment
                    ),
                    transitioned_at=arranged.accessed_at,
                )
            result = _direct_service(arranged).prepare_supervised(_direct_command(arranged))

            self.assertIs(result.state, PrepareSupervisedComputerCommandState.APPROVED_EXISTS)
            self.assertEqual(arranged.currentness._state, "ready")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "ready")  # noqa: SLF001
            self.assertFalse(arranged.base.computer_resource._used)  # noqa: SLF001
            self.assertEqual(
                object.__getattribute__(
                    arranged.base.computer_resource._prepared_resource,  # noqa: SLF001
                    "_state",
                ),
                "ready",
            )
            self.assertEqual(
                read_durable_sequential_run_challenge(
                    app_home=arranged.base.app_home,
                    challenge_id=original.challenge_id,
                ),
                approved,
            )
            _revoke(arranged.base.app_home, original, profile="sequential")

    def test_real_sequential_refusal_preserves_approved_direct_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            sequential = arranged.prepared.challenge
            release_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=sequential.payload["authority_scope"],
                physical_resource_lock_id=sequential.payload["physical_resource_lock_id"],
                challenge_id=sequential.challenge_id,
                profile="sequential",
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                return_value=arranged.accessed_at,
            ):
                denied = apply_cli_sequential_run_challenge_decision(
                    app_home=arranged.base.app_home,
                    expected=sequential,
                    prepare_result=arranged.prepare_result,
                    approval_phrase=None,
                    transitioned_at=arranged.accessed_at,
                )
            self.assertIs(denied.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                connection.execute(
                    "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
                    (sequential.challenge_id,),
                )
                connection.commit()

            direct = _direct_service(arranged).prepare_supervised(_direct_command(arranged))
            self.assertIs(direct.state, PrepareSupervisedComputerCommandState.PREPARED)
            assert isinstance(direct.prepare_result, ComputerExecutionPrepareResult)
            direct_challenge = read_durable_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.base.mounted_runtime.loading_result
                ),
                challenge_id=direct.prepare_result.plan.challenge_id,
            )
            assert direct_challenge is not None
            direct_decision = apply_presenter_decision(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.base.mounted_runtime.loading_result
                ),
                expected=direct_challenge,
                presenter_approved=True,
                transitioned_at=arranged.consumed_at,
            )
            self.assertIs(
                direct_decision.state,
                ComputerChallengePresenterDecisionState.APPROVED,
            )
            catalog = arranged.base.mounted_runtime.computer_resources
            direct_preparations = tuple(
                preparation
                for preparation in catalog._preparations.values()  # noqa: SLF001
                if preparation is not arranged.base.computer_resource._prepared_resource  # noqa: SLF001
            )
            self.assertEqual(len(direct_preparations), 1)

            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                return_value=arranged.consumed_at,
            ):
                refused = _prepare_local_cli_sequential_run_initial_challenge(
                    app_home=arranged.base.app_home,
                    authority_scope=arranged.authority_scope_name,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    computer_policy=arranged.computer_policy,
                    computer_limits=arranged.computer_limits,
                    live_currentness=arranged.currentness,
                    now=arranged.issued_at,
                )
            self.assertIs(
                refused.state,
                SequentialRunInitialChallengePreparationState.APPROVED_EXISTS,
            )
            self.assertEqual(
                object.__getattribute__(direct_preparations[0], "_state"),
                "ready",
            )
            revoke_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=direct_challenge.authority_scope,
                physical_resource_lock_id=direct_challenge.physical_resource_lock_id,
                challenge_id=direct_challenge.challenge_id,
                profile="direct",
            )

    def test_consumption_transfers_before_postcommit_direct_contender(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            contender_results: list[object] = []

            def contend() -> None:
                contender_results.append(
                    _direct_service(arranged).prepare_supervised(_direct_command(arranged))
                )

            initialized = _present_with_postcommit_contender(arranged, contend)
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertEqual(arranged.currentness._state, "transferred")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "transferred")  # noqa: SLF001
            self.assertEqual(len(contender_results), 1)
            direct = contender_results[0]
            self.assertIs(direct.state, PrepareSupervisedComputerCommandState.PREPARED)
            assert isinstance(direct.prepare_result, ComputerExecutionPrepareResult)
            revoke_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=arranged.authority_scope_name,
                physical_resource_lock_id=(
                    arranged.binding.computer_binding["physical_resource_lock_id"]
                ),
                challenge_id=direct.prepare_result.plan.challenge_id,
                profile="direct",
            )

    def test_consumption_transfers_before_postcommit_sequential_contender(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            replacement = _sequential_replacement(
                original,
                issued_at=arranged.consumed_at,
            )
            contender_results: list[object] = []
            replacement_owner = _RecordingLiveOwner()

            def contend() -> None:
                with live_computer_challenge_transition(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=(replacement.payload["physical_resource_lock_id"]),
                ):
                    persistence = _prepare_sequential(
                        arranged.base.app_home,
                        replacement,
                    )
                    reconcile_live_computer_challenge_owner(
                        app_home=arranged.base.app_home,
                        authority_scope=replacement.payload["authority_scope"],
                        physical_resource_lock_id=(
                            replacement.payload["physical_resource_lock_id"]
                        ),
                    )
                    if persistence.state is SequentialRunChallengePreparationState.PREPARED:
                        register_sequential_live_computer_challenge_owner(
                            app_home=arranged.base.app_home,
                            authority_scope=replacement.payload["authority_scope"],
                            physical_resource_lock_id=(
                                replacement.payload["physical_resource_lock_id"]
                            ),
                            challenge_id=replacement.challenge_id,
                            expires_at=replacement.payload["expires_at"],
                            owner=replacement_owner,
                            utc_clock=_fixed_utc_clock(replacement.payload["issued_at"]),
                        )
                    contender_results.append(persistence)

            initialized = _present_with_postcommit_contender(arranged, contend)
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertEqual(arranged.currentness._state, "transferred")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "transferred")  # noqa: SLF001
            self.assertEqual(len(contender_results), 1)
            self.assertIs(
                contender_results[0].state,
                SequentialRunChallengePreparationState.PREPARED,
            )
            _revoke(arranged.base.app_home, replacement, profile="sequential")
            self.assertEqual(replacement_owner.revoke_count, 1)

    def test_failed_consumption_releases_transition_for_refused_contender(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            attempted = Event()
            finished = Event()
            contender_results: list[object] = []

            def contend() -> None:
                attempted.set()
                try:
                    contender_results.append(
                        _direct_service(arranged).prepare_supervised(_direct_command(arranged))
                    )
                finally:
                    finished.set()

            worker = Thread(target=contend, daemon=True)

            def refuse(**_kwargs: object) -> SequentialAgentSessionInitializationResult:
                worker.start()
                if not attempted.wait(timeout=2):
                    raise AssertionError("contender did not reach the transition gate")
                if finished.wait(timeout=0.1):
                    raise AssertionError("contender crossed the held transition gate")
                return SequentialAgentSessionInitializationResult(
                    state="unavailable",
                    reason="forced precommit refusal",
                    custody=None,
                    consumed_challenge=None,
                )

            with patch.object(
                challenge_service,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                side_effect=refuse,
            ):
                refused = _present(arranged)
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertIs(refused.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
            self.assertEqual(len(contender_results), 1)
            self.assertIs(
                contender_results[0].state,
                PrepareSupervisedComputerCommandState.APPROVED_EXISTS,
            )

    def test_expiry_then_refused_prepare_still_revokes_stale_live_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            candidate = _sequential_replacement(
                original,
                issued_at=original.payload["expires_at"],
            )
            lock_id = original.payload["physical_resource_lock_id"]
            with patch.object(
                SQLiteComputerExecutionStore,
                "list_quarantining_physical_resource_lock_ids",
                return_value=(lock_id,),
            ):
                result = _prepare_sequential(
                    arranged.base.app_home,
                    candidate,
                    now=candidate.payload["issued_at"],
                )
            self.assertIs(
                result.state,
                SequentialRunChallengePreparationState.RESOURCE_QUARANTINED,
            )
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=original.payload["authority_scope"],
                physical_resource_lock_id=lock_id,
            )
            expired = read_durable_sequential_run_challenge(
                app_home=arranged.base.app_home,
                challenge_id=original.challenge_id,
            )
            assert expired is not None
            self.assertIs(expired.state, SequentialRunSupervisedChallengeState.EXPIRED)
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
            self.assertTrue(arranged.base.computer_resource._used)  # noqa: SLF001


def _fixed_utc_clock(timestamp: str) -> Callable[[], datetime]:
    value = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)

    def now() -> datetime:
        return value

    return now


def _direct_service(arranged: object) -> DirectSupervisedComputerExecutionService:
    return DirectSupervisedComputerExecutionService(
        app_home=arranged.base.app_home,
        storage_provider=runtime_storage_provider(
            arranged.base.app_home, arranged.base.mounted_runtime.loading_result
        ),
        catalog=arranged.base.mounted_runtime.computer_resources,
        process_gates=arranged.base.computer_process_gates,
        utc_clock=lambda: datetime.strptime(
            arranged.approved_at,
            "%Y-%m-%dT%H:%M:%SZ",
        ).replace(tzinfo=UTC),
    )


def _direct_command(arranged: object) -> PrepareSupervisedComputerCommand:
    return PrepareSupervisedComputerCommand(
        prepare_request_payload={
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": arranged.binding.computer_binding["resource_reference"],
            "request": {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["registry contender"],
                "cwd": "/tmp",
            },
        },
        command_origin="local.cli",
        authority_scope=arranged.authority_scope_name,
    )


def _present_with_postcommit_contender(
    arranged: object,
    contender: Callable[[], None],
):
    committed = Event()
    attempted = Event()
    finished = Event()
    failures: list[BaseException] = []
    original = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

    def run_contender() -> None:
        if not committed.wait(timeout=5):
            failures.append(AssertionError("consumption did not reach postcommit"))
            return
        attempted.set()
        try:
            contender()
        except BaseException as error:
            failures.append(error)
        finally:
            finished.set()

    def after_commit(**kwargs: object):
        initialized = original(**kwargs)
        if initialized.state != "initialized":
            return initialized
        committed.set()
        if not attempted.wait(timeout=2):
            raise AssertionError("contender did not reach the transition gate")
        if finished.wait(timeout=0.1):
            raise AssertionError("contender crossed the postcommit transition gate")
        return initialized

    worker = Thread(target=run_contender, daemon=True)
    worker.start()
    with patch.object(
        challenge_service,
        "_consume_approved_challenge_and_initialize_sequential_agent_session",
        side_effect=after_commit,
    ):
        result = _present(arranged)
    worker.join(timeout=5)
    if worker.is_alive():
        raise AssertionError("contender did not finish after ownership transfer")
    if failures:
        raise failures[0]
    return result


def _sequential_replacement(
    challenge: SequentialRunSupervisedChallenge,
    *,
    issued_at: str | None = None,
) -> SequentialRunSupervisedChallenge:
    commitment = "hmac-sha256:" + uuid4().hex + uuid4().hex
    presenter_nonce = base64.urlsafe_b64encode(uuid4().bytes + uuid4().bytes).rstrip(b"=")
    payload = {
        **challenge.payload,
        "challenge_id": str(uuid4()),
        "invocation_id": str(uuid4()),
        "presenter_nonce": presenter_nonce.decode("ascii"),
        "plan_commitment": commitment,
        "fingerprint": commitment[12:28],
    }
    if issued_at is not None:
        issued = datetime.strptime(issued_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        payload.update(
            issued_at=issued_at,
            state_changed_at=issued_at,
            expires_at=(issued + timedelta(seconds=300)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    return SequentialRunSupervisedChallenge(payload)


def _prepare_sequential(
    app_home: Path,
    challenge: SequentialRunSupervisedChallenge,
    *,
    now: str | None = None,
):
    with closing(connect_existing_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteSequentialRunChallengeStore(
            connection,
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            return store.prepare(
                scope=scope,
                challenge=challenge,
                now=challenge.payload["issued_at"] if now is None else now,
            )


def _prepare_direct(app_home: Path, challenge):
    with closing(connect_existing_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteComputerExecutionStore(connection, transactions=transactions)
        with transactions.transaction() as scope:
            return store.prepare_challenge(
                scope=scope,
                challenge=challenge,
                now=challenge.issued_at,
            )


def _revoke(
    app_home: Path,
    challenge: SequentialRunSupervisedChallenge,
    *,
    profile: str,
) -> None:
    revoke_live_computer_challenge_owner(
        app_home=app_home,
        authority_scope=challenge.payload["authority_scope"],
        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        challenge_id=challenge.challenge_id,
        profile=profile,
    )


if __name__ == "__main__":
    unittest.main()
