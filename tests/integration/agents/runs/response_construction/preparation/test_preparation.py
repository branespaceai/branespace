from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    PreparedLocalCliSequentialResponseConstructionRun,
    _open_approved_sequential_response_construction_initial_challenge,
    _prepare_local_cli_sequential_run_response_construction_initial_challenge,
    _present_and_approve_local_cli_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    SequentialRunResponseConstructionInitialChallengePreparationState,
    SequentialRunResponseConstructionInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
)
from branespace.app.services.agents.runs.sequential.construction.preparation import (
    preparation as preparation_module,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.attempt import (
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    _InitialChallengeRegistrationCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preparation import (
    PreparedSequentialRunResponseConstructionComposition,
    SequentialRunResponseConstructionPreparationResult,
    SequentialRunResponseConstructionPreparationState,
    _prepare_sequential_run_response_construction,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
    _SequentialPreparationSurface,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_plan_commitment_matches,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from tests.support.agents.sequential.public_preparation import (
    MEMORY_OBSERVE_PROVIDER_ID,
    MEMORY_RECALL_PROVIDER_ID,
    MEMORY_SCOPE_ID,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_PRIVATE_GOAL = "selected-v2-preparation-private-goal-9dc4e907"
_PRIVATE_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PREPARATION_ERROR = "selected v2 sequential Run preparation is unavailable."
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


class _ApprovingTerminal:
    def __enter__(self) -> _ApprovingTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if (
            b"Memory: bound" not in display_bytes
            or not expected_phrase.startswith(b"run ")
            or _PRIVATE_TOKEN.encode("ascii") in display_bytes
        ):
            raise AssertionError("selected-v2 bound plan was not presented exactly")
        return True


class SequentialResponseConstructionPreparationTests(unittest.TestCase):
    def test_zero_one_and_repeated_stages_keep_exact_order_and_same_computer(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
        ):
            for provider_ids in (
                (),
                (RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                (
                    RESPONSE_CONSTRUCTION_PROVIDER_ID,
                    RESPONSE_CONSTRUCTION_PROVIDER_ID,
                ),
            ):
                with self.subTest(provider_ids=provider_ids):
                    result = _prepare(fixture, provider_ids=provider_ids)
                    self.assertFalse(hasattr(result.result, "prepared"))
                    with self.assertRaises(TypeError):
                        result.attempt[0]  # type: ignore[index]
                    with self.assertRaises(TypeError):
                        tuple(result.attempt)  # type: ignore[arg-type]
                    for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                        with self.assertRaises(TypeError):
                            copier(result.attempt)
                    prepared = result.attempt.claim_prepared()
                    self.assertIs(
                        type(prepared),
                        PreparedSequentialRunResponseConstructionComposition,
                    )
                    prepare_result = prepared._prepare_result
                    binding = prepared._binding
                    currentness = prepared._currentness
                    memory_owner = prepared._memory_owner
                    claimed = prepared._claim_for_initial_challenge(surface=_LOCAL_CLI_SURFACE)
                    try:
                        self.assertIs(type(claimed), _InitialChallengeRegistrationCustody)
                        with self.assertRaises(TypeError):
                            claimed[0]  # type: ignore[index]
                        with self.assertRaises(TypeError):
                            tuple(claimed)  # type: ignore[arg-type]
                        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                            with self.assertRaises(TypeError):
                                copier(claimed)
                        plan = prepare_result.plan.payload
                        self.assertEqual(
                            plan["execution_profile"],
                            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                        )
                        self.assertEqual(
                            binding.payload["execution_profile"], plan["execution_profile"]
                        )
                        self.assertNotIn("image_generation_binding", binding.payload)
                        self.assertNotIn("web_search_binding", binding.payload)
                        packet = prepare_result.challenge_packet
                        descriptor = packet.safe_computer_resource_descriptor.payload
                        self.assertEqual(
                            tuple(
                                plan["response_construction"]["selection"]["operator_provider_ids"]
                            ),
                            provider_ids,
                        )
                        self.assertEqual(
                            tuple(
                                stage["provider_id"]
                                for stage in plan["response_construction"]["stages"]
                            ),
                            provider_ids,
                        )
                        self.assertEqual(
                            tuple(
                                stage["ordinal"]
                                for stage in plan["response_construction"]["stages"]
                            ),
                            tuple(range(1, len(provider_ids) + 1)),
                        )
                        self.assertEqual(
                            descriptor["resource_reference"],
                            plan["resource_reference"],
                        )
                        self.assertEqual(
                            descriptor["resource_reference"],
                            binding.computer_binding["resource_reference"],
                        )
                        self.assertEqual(
                            descriptor["descriptor_digest"],
                            plan["resource_descriptor_digest"],
                        )
                        self.assertEqual(
                            descriptor["descriptor_digest"],
                            binding.computer_binding["resource_descriptor_digest"],
                        )
                        self.assertEqual(
                            plan["warning_id"], SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID
                        )
                        self.assertTrue(
                            sequential_run_response_construction_plan_commitment_matches(
                                prepare_result.plan,
                                challenge_token=packet.challenge_token,
                                plan_commitment=prepare_result.plan_commitment,
                            )
                        )
                        self.assertIsNone(memory_owner)
                        self.assertIsNotNone(currentness)
                    finally:
                        result.attempt.settle_cleanup()

    def test_preflight_and_cross_family_fail_before_token_without_reveal(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
        ):
            with patch.object(SequentialRunChallengeToken, "generate") as generate:
                missing = _prepare(
                    fixture,
                    provider_ids=("com.example.missing.response_provider",),
                )
                cross_family = _prepare(fixture, selection={})
            generate.assert_not_called()
            for result in (missing, cross_family):
                self.assertIs(
                    result.state,
                    SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
                )
                self.assertFalse(hasattr(result.result, "prepared"))
                self.assertNotIn(_PRIVATE_GOAL, repr(result))
                self.assertNotIn("missing.response_provider", repr(result))

    def test_copied_plan_from_another_resource_is_rejected_content_free(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
        ):
            exact_builder = preparation_module._prepare_result_and_computer_plan

            def copied_plan(**values: object):
                prepare_result, computer_plan = exact_builder(**values)  # type: ignore[arg-type]
                payload = dict(computer_plan.payload)
                descriptor = dict(computer_plan.payload["safe_resource_descriptor"])
                descriptor["resource_reference"] = str(uuid4())
                payload["safe_resource_descriptor"] = descriptor
                return prepare_result, AgentRunSequentialComputerPlan(payload)

            with patch.object(
                preparation_module,
                "_prepare_result_and_computer_plan",
                side_effect=copied_plan,
            ):
                result = _prepare(fixture)
            self.assertIs(
                result.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertFalse(hasattr(result.result, "prepared"))
            self.assertNotIn(_PRIVATE_GOAL, repr(result))
            self.assertNotIn(_PRIVATE_TOKEN, repr(result))

    def test_claim_rejects_cross_surface_with_fixed_traceback_and_remains_revocable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
        ):
            result = _prepare(fixture)
            prepared = result.attempt.claim_prepared()
            equal_but_unowned = _SequentialPreparationSurface(
                command_origin=_LOCAL_CLI_SURFACE.command_origin,
                authority_scope=_LOCAL_CLI_SURFACE.authority_scope,
                presenter_id=_LOCAL_CLI_SURFACE.presenter_id,
                approval_method=_LOCAL_CLI_SURFACE.approval_method,
                presenter_session_id=None,
                shell_origin=None,
                presenter_registry=None,
            )
            try:
                prepared._claim_for_initial_challenge(surface=equal_but_unowned)
            except RuntimeError as raised:
                self.assertEqual(
                    str(raised),
                    "selected v2 sequential Run preparation is unavailable.",
                )
                self.assertIsNone(raised.__cause__)
                self.assertIsNone(raised.__context__)
                traceback = raised.__traceback__
                retained = []
                while traceback is not None:
                    if traceback.tb_frame.f_globals.get("__name__", "").startswith("branespace."):
                        retained.extend(traceback.tb_frame.f_locals.values())
                    traceback = traceback.tb_next
                self.assertNotIn(prepared, retained)
                self.assertNotIn(_PRIVATE_GOAL, repr(retained))
                self.assertNotIn(_PRIVATE_TOKEN, repr(retained))
            else:
                self.fail("cross-surface claim unexpectedly succeeded")
            result.attempt.settle_cleanup()

    def test_bound_preparation_reaches_honest_approved_owner(self) -> None:
        with _arranged_bound_response_construction() as arranged:
            approved = arranged.approved
            self.assertEqual(approved._state, "published")
            self.assertIs(
                type(approved._memory_owner),
                SequentialResponseConstructionBoundMemoryInitialOwner,
            )
            self.assertEqual(
                approved._memory_owner.prepare_result.plan.payload["memory_mode"],
                "bound",
            )
        self.assertEqual(approved._state, "abandoned")
        self.assertIsNone(approved._source)
        self.assertIsNone(approved._memory_owner)


@contextmanager
def _arranged_bound_response_construction() -> Iterator[_BoundApprovalArrangement]:
    with (
        tempfile.TemporaryDirectory() as temporary,
        sequential_runtime_fixture(
            Path(temporary),
            handler_source=_HANDLER_SOURCE,
            goal_text=_PRIVATE_GOAL,
            memory_mode="bound",
            with_response_construction_provider=True,
        ) as fixture,
    ):
        preparation = _prepare(
            fixture,
            provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
            memory_mode="bound",
        )
        composition = preparation.attempt.claim_prepared()
        if type(composition) is not PreparedSequentialRunResponseConstructionComposition:
            raise AssertionError("bound selected-v2 preparation did not retain its composition")
        memory_owner = composition._memory_owner
        registration = composition._claim_for_initial_challenge(surface=_LOCAL_CLI_SURFACE)
        if type(memory_owner) is not SequentialResponseConstructionBoundMemoryInitialOwner:
            preparation.attempt.settle_cleanup()
            raise AssertionError("bound selected-v2 preparation lost its Memory owner")
        initial = _prepare_local_cli_sequential_run_response_construction_initial_challenge(
            registration_custody=registration,
        )
        if (
            initial.state
            is not SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
            or type(initial.prepared) is not PreparedLocalCliSequentialResponseConstructionRun
        ):
            raise AssertionError("bound selected-v2 durable challenge was not prepared")
        preparation.attempt.acknowledge_registration(
            prepared=composition,
            registration=registration,
        )
        prepared = initial.prepared
        destination = _open_approved_sequential_response_construction_initial_challenge()
        with patch(
            "branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter.open_local_computer_execution_controlling_terminal",
            return_value=_ApprovingTerminal(),
        ):
            result = _present_and_approve_local_cli_sequential_response_construction_run(
                prepared,
                approved_destination=destination,
            )
        if result.state is not SequentialRunResponseConstructionInitialChallengeState.APPROVED:
            raise AssertionError("bound selected-v2 challenge was not approved")
        try:
            yield _BoundApprovalArrangement(fixture=fixture, approved=destination)
        finally:
            if destination._state == "published":
                prepared._complete_approval_abandon(destination)


class _BoundApprovalArrangement:
    __slots__ = ("approved", "fixture")

    def __init__(
        self,
        *,
        fixture: SequentialRuntimeFixture,
        approved: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ) -> None:
        self.fixture = fixture
        self.approved = approved


def _selection(
    *provider_ids: str,
) -> contract.AgentRunSequentialResponseConstructionSelection:
    return contract.AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "operator_provider_ids": list(provider_ids),
        }
    )


def _prepare(
    fixture: SequentialRuntimeFixture,
    *,
    provider_ids: tuple[str, ...] = (),
    selection: object | None = None,
    memory_mode: str = "disabled",
    surface: _SequentialPreparationSurface = _LOCAL_CLI_SURFACE,
) -> _PreparationInvocation:
    memory_selectors = (
        None
        if memory_mode == "disabled"
        else (
            MEMORY_RECALL_PROVIDER_ID,
            MEMORY_OBSERVE_PROVIDER_ID,
            MEMORY_SCOPE_ID,
        )
    )
    attempt = _SequentialResponseConstructionPreparationAttemptOwner()
    result = _prepare_sequential_run_response_construction(
        attempt=attempt,
        surface=surface,
        selection=_selection(*provider_ids) if selection is None else selection,  # type: ignore[arg-type]
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,  # type: ignore[arg-type]
        vault=RecordingReadWriteVault(),
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        memory_selectors=memory_selectors,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            },
        ),
        computer_allowance=2,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )
    return _PreparationInvocation(result=result, attempt=attempt)


class _PreparationInvocation:
    __slots__ = ("attempt", "result")

    def __init__(
        self,
        *,
        result: SequentialRunResponseConstructionPreparationResult,
        attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    ) -> None:
        self.result = result
        self.attempt = attempt

    @property
    def state(self) -> SequentialRunResponseConstructionPreparationState:
        return self.result.state

    def __repr__(self) -> str:
        return repr(self.result)


if __name__ == "__main__":
    unittest.main()
