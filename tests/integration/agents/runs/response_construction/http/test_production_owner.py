from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    PreparedLocalHttpSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.attempt import (
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.commands.sqlite_metadata import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    production_owner as owner_module,
)
from branespace.app.services.agents.runs.sequential.http.construction.production_owner import (
    ProductionSequentialHttpResponseConstructionChallengeOwnerFactory,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunResponseConstructionPrepareRequest,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
)
from tests.integration.agents.runs.response_construction.http.test_approval_source import (
    _PREDICATES,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _HANDLER_SOURCE,
    _PRIVATE_GOAL,
    _selection,
)
from tests.integration.agents.runs.sequential.admission.test_http_preparation import (
    _proof,
    _web_presenter,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class SequentialResponseConstructionHttpProductionOwnerTests(unittest.TestCase):
    def test_real_prepare_approval_classification_preflight_and_retryable_close(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
            patch.object(
                owner_module,
                "default_secret_vault_registry",
                return_value=RecordingReadWriteVault(),
            ),
        ):
            factory = ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                verified_authority_scope=f"app_home:{fixture.app_home}",
                computer_process_gates=ComputerExecutionProcessGates(),
                metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(
                    app_home=fixture.app_home
                ),
                presenter_registry=presenter.registry,
                shell_origin=presenter.session.shell_origin,
            )
            owner = factory.create_owner()
            prepared = owner.prepare_response_construction(
                _request(fixture, presenter_session_id=presenter.session.presenter_session_id)
            )
            prepare_result = prepared.prepare_result
            self.assertIsNotNone(prepare_result)
            challenge = owner._source._prepared_challenge.challenge
            presenter.clock.value += timedelta(seconds=1)
            outcome = owner.decide_response_construction_initial_approval(
                SequentialHttpResponseConstructionInitialApprovalCommand(
                    challenge_packet=prepare_result.challenge_packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=_proof(
                        challenge=challenge,
                        session=presenter.session,
                        decision=SequentialRunApprovalDecisionValue.APPROVE,
                    ),
                )
            )
            self.assertIs(outcome.result.state, SequentialRunApprovalDecisionResultState.APPROVED)
            self.assertIs(
                outcome.ownership_disposition,
                SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED,
            )
            classified = owner.classify_response_construction_initial_approval()
            self.assertTrue(
                classified.result.state
                in {
                    SequentialRunApprovalDecisionResultState.APPROVED,
                    SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
                }
            )
            command = SequentialHttpResponseConstructionStartCommand(
                challenge_packet=prepare_result.challenge_packet
            )
            value = owner.preflight_response_construction_start(
                command,
                verified_authority_scope=f"app_home:{fixture.app_home}",
            )
            self.assertEqual(value.challenge_id, prepare_result.challenge_packet.challenge_id)
            source = owner._source
            scope = owner._runtime_scope
            owner.close()
            owner.close()
            self.assertEqual(source._state, "abandoned")
            self.assertFalse(scope.active)
            self.assertTrue(owner._closed)

    def test_owner_can_close_before_preparation_without_losing_scope(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
        ):
            owner = ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                verified_authority_scope=f"app_home:{fixture.app_home}",
                computer_process_gates=ComputerExecutionProcessGates(),
                metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(
                    app_home=fixture.app_home
                ),
                presenter_registry=None,
                shell_origin=None,
            ).create_owner()
            scope = owner._runtime_scope
            owner.close()
            self.assertTrue(owner._closed)
            self.assertFalse(scope.active)

    def test_close_reconciles_transferred_registration_after_publish_return_loss(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
            patch.object(
                owner_module,
                "default_secret_vault_registry",
                return_value=RecordingReadWriteVault(),
            ),
        ):
            owner = _owner(fixture, presenter=presenter)
            source = owner._source
            destination = owner._approved_destination
            scope = owner._runtime_scope
            with patch.object(
                PreparedLocalHttpSequentialResponseConstructionRun,
                "_publish_registered_preparation",
                side_effect=RuntimeError("publish return lost"),
            ):
                result = owner.prepare_response_construction(
                    _request(
                        fixture,
                        presenter_session_id=presenter.session.presenter_session_id,
                    )
                )
            self.assertIs(
                result.state,
                SequentialRunResponseConstructionInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertEqual(source._state, "prepared_deposited")
            self.assertIsNone(owner._preparation_attempt)

            owner.close()

            self.assertEqual(source._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")
            self.assertFalse(scope.active)
            self.assertTrue(owner._closed)

    def test_close_reconciles_ready_source_after_prepare_result_revalidation_failure(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
            patch.object(
                owner_module,
                "default_secret_vault_registry",
                return_value=RecordingReadWriteVault(),
            ),
        ):
            owner = _owner(fixture, presenter=presenter)
            source = owner._source
            destination = owner._approved_destination
            scope = owner._runtime_scope
            with (
                patch.object(
                    owner_module,
                    "revalidate_response_construction_prepare_result",
                    side_effect=ValueError("revalidation interrupted"),
                ),
                self.assertRaises(SequentialHttpChallengeOwnerUnavailableError),
            ):
                owner.prepare_response_construction(
                    _request(
                        fixture,
                        presenter_session_id=presenter.session.presenter_session_id,
                    )
                )
            self.assertEqual(source._state, "ready")

            owner.close()

            self.assertEqual(source._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")
            self.assertFalse(scope.active)
            self.assertTrue(owner._closed)

    def test_cleanup_required_close_retries_attempt_before_abandon_and_scope_revoke(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
            patch.object(
                owner_module,
                "default_secret_vault_registry",
                return_value=RecordingReadWriteVault(),
            ),
        ):
            owner = _owner(fixture, presenter=presenter)
            attempt = owner._preparation_attempt
            source = owner._source
            destination = owner._approved_destination
            scope = owner._runtime_scope
            with patch.object(
                _SequentialResponseConstructionPreparationAttemptOwner,
                "acknowledge_registration",
                side_effect=RuntimeError("acknowledgement return lost"),
            ):
                result = owner.prepare_response_construction(
                    _request(
                        fixture,
                        presenter_session_id=presenter.session.presenter_session_id,
                    )
                )
            self.assertIs(
                result.state,
                SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED,
            )
            self.assertIs(owner._preparation_attempt, attempt)
            self.assertEqual(source._state, "ready")

            original_settle = _SequentialResponseConstructionPreparationAttemptOwner.settle_cleanup
            settle_calls = 0

            def _fail_once(value):
                nonlocal settle_calls
                settle_calls += 1
                if settle_calls == 1:
                    raise RuntimeError("cleanup interrupted")
                return original_settle(value)

            with patch.object(
                _SequentialResponseConstructionPreparationAttemptOwner,
                "settle_cleanup",
                _fail_once,
            ):
                with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                    owner.close()
                self.assertFalse(owner._closed)
                self.assertIs(owner._preparation_attempt, attempt)
                self.assertEqual(source._state, "ready")
                self.assertTrue(scope.active)
                owner.close()

            self.assertEqual(attempt._state, "acknowledged")
            self.assertEqual(source._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")
            self.assertFalse(scope.active)
            self.assertTrue(owner._closed)


def _request(fixture, *, presenter_session_id: str):
    return SequentialRunResponseConstructionPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "agent_provider_id": AGENT_PROVIDER_ID,
            "model_provider_id": MODEL_INFER_PROVIDER_ID,
            "model_id": RETENTION_MODEL_ID,
            "presenter_session_id": presenter_session_id,
            "memory_mode": "disabled",
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": fixture.binding.computer_binding["resource_reference"],
            "computer_cwd": "/tmp",
            "computer_predicates": [dict(predicate) for predicate in _PREDICATES],
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 60,
            "request": {
                "schema_version": 1,
                "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
            },
            "response_construction_selection": {
                "schema_id": _selection(RESPONSE_CONSTRUCTION_PROVIDER_ID).payload["schema_id"],
                "schema_version": 1,
                "operator_provider_ids": [RESPONSE_CONSTRUCTION_PROVIDER_ID],
            },
        }
    )


def _owner(fixture, *, presenter):
    return ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        verified_authority_scope=f"app_home:{fixture.app_home}",
        computer_process_gates=ComputerExecutionProcessGates(),
        metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home),
        presenter_registry=presenter.registry,
        shell_origin=presenter.session.shell_origin,
    ).create_owner()


if __name__ == "__main__":
    unittest.main()
