from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.http_response_construction_ceremony import (
    _apply_verified_web_local_http_response_construction_decision,
    _classify_local_http_response_construction_decision,
    _preflight_local_http_response_construction_start,
    _prepare_and_register_local_http_response_construction_challenge,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge import (
    _open_approved_sequential_response_construction_initial_challenge,
    _open_prepared_local_http_sequential_response_construction_run,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_contracts import (
    PreparedLocalHttpSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agent_runs.sequential.response_construction_preparation_attempt import (
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_preparation_owner import (
    _InitialChallengeRegistrationCustody,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
)
from tests.integration.agents.runs.test_sequential_agent_http_preparation import (
    _proof,
    _web_presenter,
)
from tests.integration.agents.runs.test_sequential_response_construction_http_approval_source import (
    _PREDICATES,
    _http_surface,
    _later,
)
from tests.integration.agents.runs.test_sequential_response_construction_preparation import (
    _HANDLER_SOURCE,
    _PRIVATE_GOAL,
    _selection,
)
from tests.support.agents.sequential_runtime import (
    AGENT_PROVIDER_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    sequential_runtime_fixture,
)
from tests.support.memory.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class SequentialResponseConstructionHttpCeremonyTests(unittest.TestCase):
    def test_exact_http_prepare_web_approval_classification_and_start_preflight(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
        ):
            surface = _http_surface(fixture, presenter=presenter)
            source = _open_prepared_local_http_sequential_response_construction_run()
            destination = _open_approved_sequential_response_construction_initial_challenge()
            attempt = _SequentialResponseConstructionPreparationAttemptOwner()
            state = _prepare_and_register_local_http_response_construction_challenge(
                source=source,
                attempt=attempt,
                surface=surface,
                selection=_selection(RESPONSE_CONSTRUCTION_PROVIDER_ID),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                runtime_scope=fixture.runtime_scope,
                vault=RecordingReadWriteVault(),
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_INFER_PROVIDER_ID,
                model_id=RETENTION_MODEL_ID,
                memory_selectors=None,
                resource_reference=fixture.binding.computer_binding["resource_reference"],
                computer_cwd="/tmp",
                computer_predicates=_PREDICATES,
                computer_allowance=2,
                delegation_lifetime_seconds=60,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
                },
            )
            self.assertIs(
                state,
                SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
            )
            prepare_result = source._prepare_result
            prepared = source._prepared_challenge
            challenge = prepared.challenge
            now = _later(challenge.payload["issued_at"], 1)
            presenter.clock.value += timedelta(seconds=1)
            result, retained = _apply_verified_web_local_http_response_construction_decision(
                source=source,
                destination=destination,
                surface=surface,
                host_generation_id=(fixture.mounted_runtime.computer_resources.host_generation_id),
                challenge_packet=prepare_result.challenge_packet,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                presenter_proof=_proof(
                    challenge=challenge,
                    session=presenter.session,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                ),
                now=now,
            )
            self.assertIs(result.state, SequentialRunApprovalDecisionResultState.APPROVED)
            self.assertTrue(retained)
            classified, classified_retained = _classify_local_http_response_construction_decision(
                source=source,
                destination=destination,
                challenge_packet=prepare_result.challenge_packet,
                now=now,
            )
            self.assertIs(
                classified.state,
                SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
            )
            self.assertTrue(classified_retained)
            command_input = _preflight_local_http_response_construction_start(
                source=source,
                destination=destination,
                challenge_packet=prepare_result.challenge_packet,
                verified_authority_scope=challenge.payload["authority_scope"],
                now=now,
            )
            self.assertEqual(command_input.challenge_id, challenge.challenge_id)
            self.assertEqual(command_input.plan_commitment, prepare_result.plan_commitment)
            source._complete_approval_abandon(destination)
            self.assertEqual(source._state, "abandoned")

    def test_preparation_registration_return_loss_is_replayed_exactly(self) -> None:
        def interrupt_after(exact_method):
            interrupted = False

            def replacement(
                owner: object,
                *args: object,
                **values: object,
            ) -> None:
                nonlocal interrupted
                exact_method(owner, *args, **values)
                if not interrupted:
                    interrupted = True
                    raise KeyboardInterrupt("simulated return loss")

            return replacement, lambda: interrupted

        operations = (
            (
                PreparedLocalHttpSequentialResponseConstructionRun,
                "_deposit_registered_preparation",
            ),
            (
                _InitialChallengeRegistrationCustody,
                "transfer_after_registered",
            ),
            (
                PreparedLocalHttpSequentialResponseConstructionRun,
                "_publish_registered_preparation",
            ),
            (
                _SequentialResponseConstructionPreparationAttemptOwner,
                "acknowledge_registration",
            ),
        )
        for owner_type, method_name in operations:
            with (
                self.subTest(method=method_name),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary),
                    handler_source=_HANDLER_SOURCE,
                    goal_text=_PRIVATE_GOAL,
                    with_response_construction_provider=True,
                ) as fixture,
                _web_presenter(fixture) as presenter,
            ):
                surface = _http_surface(fixture, presenter=presenter)
                source = _open_prepared_local_http_sequential_response_construction_run()
                attempt = _SequentialResponseConstructionPreparationAttemptOwner()
                exact_method = getattr(owner_type, method_name)
                replacement, was_interrupted = interrupt_after(exact_method)

                with patch.object(owner_type, method_name, new=replacement):
                    state = self._prepare(fixture, surface, source, attempt)
                self.assertTrue(was_interrupted())
                self.assertIs(
                    state,
                    SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
                )
                self.assertEqual(source._state, "ready")
                self.assertEqual(attempt._state, "acknowledged")
                destination = _open_approved_sequential_response_construction_initial_challenge()
                source._complete_approval_abandon(destination)
                self.assertEqual(source._state, "abandoned")

    def _prepare(self, fixture, surface, source, attempt):
        return _prepare_and_register_local_http_response_construction_challenge(
            source=source,
            attempt=attempt,
            surface=surface,
            selection=_selection(RESPONSE_CONSTRUCTION_PROVIDER_ID),
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=fixture.mounted_runtime,
            runtime_scope=fixture.runtime_scope,
            vault=RecordingReadWriteVault(),
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_INFER_PROVIDER_ID,
            model_id=RETENTION_MODEL_ID,
            memory_selectors=None,
            resource_reference=fixture.binding.computer_binding["resource_reference"],
            computer_cwd="/tmp",
            computer_predicates=_PREDICATES,
            computer_allowance=2,
            delegation_lifetime_seconds=60,
            request_payload={
                "schema_version": 1,
                "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
            },
        )


if __name__ == "__main__":
    unittest.main()
