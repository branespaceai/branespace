from __future__ import annotations

import copy
import pickle
import unittest
from collections.abc import Mapping
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.construction.production import (
    command_projection as subject,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    _SequentialExecutionStrictReadbackEvidence,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
    _v1_challenge,
    _v2_challenge,
)

_INSPECTION_READER = Mock(spec=("read_sequential_inspection_snapshot",))
_CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
_INVOCATION_ID = "00000000-0000-4000-8000-000000000002"
_JOB_ID = "00000000-0000-4000-8000-000000000003"
_RUN_ID = "00000000-0000-4000-8000-000000000006"
_DELEGATION_ID = "00000000-0000-4000-8000-000000000007"
_FINAL_MOVE_ID = "00000000-0000-4000-8000-000000000008"

_PRE_LIFECYCLE_REASONS = {
    AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED: ("authority_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: "unavailable",
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: (
        "approval_required"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: (
        "challenge_expired"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: ("approval_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: (
        "idempotency_conflict"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: ("outcome_unknown"),
}


class _PrivateBaseException(BaseException):
    pass


class SequentialResponseConstructionCommandProjectionTests(unittest.TestCase):
    def test_every_admitted_pre_lifecycle_state_projects_exact_v2(self) -> None:
        cases = (
            (
                AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
                None,
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                None,
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
                _challenge("prepared"),
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
                _challenge("expired"),
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
                _challenge("denied"),
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
                None,
            ),
            (
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                None,
            ),
        )

        for state, challenge in cases:
            with self.subTest(state=state.value):
                result = subject.project_sequential_response_construction_pre_lifecycle_result(
                    state=state,
                    challenge=challenge,
                )

                pair_present = challenge is not None
                self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
                self.assertEqual(
                    result.to_payload(),
                    _expected_payload(
                        state=state.value,
                        reason_code=_PRE_LIFECYCLE_REASONS[state],
                        lifecycle_present=False,
                        pair_present=pair_present,
                    ),
                )
                self.assertNotIn("response", result.to_payload())

    def test_approval_denied_accepts_every_currentness_or_presenter_invalidation(
        self,
    ) -> None:
        accepted = (
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.POLICY_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PREDICATE_CHANGED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
        )

        for code in accepted:
            with self.subTest(invalidation_code=code.value):
                result = subject.project_sequential_response_construction_pre_lifecycle_result(
                    state=(
                        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED
                    ),
                    challenge=_invalidated_challenge(code),
                )

                self.assertEqual(
                    result.to_payload(),
                    _expected_payload(
                        state="approval_denied",
                        reason_code="approval_denied",
                        lifecycle_present=False,
                        pair_present=True,
                    ),
                )

    def test_expiry_and_replacement_are_not_approval_denial(self) -> None:
        challenges = (
            _challenge("expired"),
            _invalidated_challenge(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED
            ),
        )

        for challenge in challenges:
            with (
                self.subTest(invalidation_code=challenge.invalidation_code.value),
                self.assertRaises(
                    subject.SequentialResponseConstructionCommandProjectionError
                ) as raised,
            ):
                subject.project_sequential_response_construction_pre_lifecycle_result(
                    state=(
                        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED
                    ),
                    challenge=challenge,
                )
            _assert_sanitized_exception(self, raised.exception)

    def test_pre_lifecycle_projection_rejects_cross_family_and_unproven_states(self) -> None:
        invalid_calls = (
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
                "challenge": _v1_challenge(),
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
                "challenge": _challenge("prepared"),
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
                "challenge": _challenge("expired"),
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                "challenge": _challenge("prepared"),
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
                "challenge": None,
            },
            {
                "state": AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                "challenge": None,
            },
        )

        for arguments in invalid_calls:
            with (
                self.subTest(state=arguments["state"]),
                self.assertRaises(
                    subject.SequentialResponseConstructionCommandProjectionError
                ) as raised,
            ):
                subject.project_sequential_response_construction_pre_lifecycle_result(**arguments)
            self.assertIsNone(raised.exception.__cause__)

    def test_marker_validation_error_drops_private_exception_context(self) -> None:
        exception_canary = object()
        with (
            patch.object(
                subject,
                "uuid",
                side_effect=_PrivateBaseException(exception_canary),
            ),
            self.assertRaisesRegex(TypeError, "marker is unavailable") as raised,
        ):
            subject.SequentialResponseConstructionRequired(
                challenge_id=_CHALLENGE_ID,
                invocation_id=_INVOCATION_ID,
                job_id=_JOB_ID,
                run_id=_RUN_ID,
                delegation_id=_DELEGATION_ID,
                resource_quarantined=False,
                observation_lane_state=(subject.AgentRunSequentialObservationLaneState.DISABLED),
            )

        _assert_sanitized_exception(self, raised.exception, exception_canary)

    def test_pre_lifecycle_error_drops_challenge_token_and_plan(self) -> None:
        token_canary = object()
        plan_canary = object()
        exception_canary = object()
        challenge = {
            "challenge_token": token_canary,
            "plan": plan_canary,
        }
        calls = (
            (
                "helper",
                lambda: subject._pre_lifecycle_challenge(
                    challenge,
                    state=(
                        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED
                    ),
                ),
            ),
            (
                "public",
                lambda: subject.project_sequential_response_construction_pre_lifecycle_result(
                    state=(
                        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED
                    ),
                    challenge=challenge,
                ),
            ),
        )
        for label, call in calls:
            with (
                self.subTest(boundary=label),
                patch.object(
                    subject,
                    "revalidate_sequential_run_response_construction_supervised_challenge",
                    side_effect=_PrivateBaseException(exception_canary),
                ),
                self.assertRaises(
                    subject.SequentialResponseConstructionCommandProjectionError
                ) as raised,
            ):
                call()

            _assert_sanitized_exception(
                self,
                raised.exception,
                token_canary,
                plan_canary,
                exception_canary,
            )

    def test_consumed_challenge_error_drops_inputs_and_private_context(self) -> None:
        token_canary = object()
        plan_canary = object()
        exception_canary = object()
        challenge = {
            "challenge_token": token_canary,
            "plan": plan_canary,
        }
        execution = _execution()
        calls = (
            (
                "helper",
                lambda: subject._consumed_challenge(challenge, execution=execution),
            ),
            (
                "public",
                lambda: subject.project_sequential_response_construction_execution_result(
                    inspection_reader=_INSPECTION_READER,
                    consumed_challenge=challenge,
                    execution=execution,
                ),
            ),
        )
        for label, call in calls:
            with (
                self.subTest(boundary=label),
                patch.object(
                    subject,
                    "revalidate_sequential_run_response_construction_supervised_challenge",
                    side_effect=_PrivateBaseException(exception_canary),
                ),
                self.assertRaises(
                    subject.SequentialResponseConstructionCommandProjectionError
                ) as raised,
            ):
                call()

            _assert_sanitized_exception(
                self,
                raised.exception,
                challenge,
                execution,
                token_canary,
                plan_canary,
                exception_canary,
            )

    def test_lane_error_drops_invalid_scalar_and_enum_exception(self) -> None:
        lane_canary = "PRIVATE_INVALID_LANE_CANARY"

        with self.assertRaises(
            subject.SequentialResponseConstructionCommandProjectionError
        ) as raised:
            subject._lane(lane_canary)

        _assert_sanitized_exception(self, raised.exception, lane_canary)

    def test_strict_non_success_preserves_exact_lifecycle_metadata(self) -> None:
        cases = (
            ("failed", "worker_failed", "failed"),
            ("cancelled", "operator_cancelled", "outcome_unknown"),
            ("unavailable", "unavailable", "disabled"),
            ("outcome_unknown", "outcome_unknown", "in_progress"),
        )
        for state, reason_code, lane in cases:
            evidence = _evidence(
                state=state,
                reason_code=reason_code,
                lane=lane,
                resource_quarantined=True,
            )
            with self.subTest(state=state, lane=lane):
                result = self._project(evidence)

                self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
                self.assertEqual(
                    result.to_payload(),
                    _expected_payload(
                        state=state,
                        reason_code=reason_code,
                        lifecycle_present=True,
                        lane=lane,
                        resource_quarantined=True,
                    ),
                )
                self.assertIs(
                    result.disclosure_disposition,
                    AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
                )
                self.assertIsNone(result.disclosure)

    def test_correlated_success_mismatch_retains_lifecycle_unknown(self) -> None:
        evidence = _evidence(
            state="outcome_unknown",
            reason_code="outcome_unknown",
            lane="in_progress",
        )

        result = self._project(evidence)

        self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
        self.assertTrue(result.lifecycle_present)
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        )
        self.assertIs(
            result.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        )
        self.assertEqual(result.observation_lane_state.value, "in_progress")

    def test_missing_readback_preserves_exact_unavailable_or_unknown_state(self) -> None:
        for state in ("unavailable", "outcome_unknown"):
            with self.subTest(state=state):
                result = self._project(
                    _evidence(
                        state=state,
                        reason_code=state,
                        lifecycle_present=False,
                    )
                )

                self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
                self.assertEqual(
                    result.to_payload(),
                    _expected_payload(
                        state=state,
                        reason_code=state,
                        lifecycle_present=False,
                    ),
                )

    def test_strict_success_returns_only_response_free_noncopyable_marker(self) -> None:
        evidence = _evidence(
            state="succeeded",
            reason_code=None,
            response=_response("PRIVATE_RESPONSE_SENTINEL"),
        )

        result = self._project(evidence)

        self.assertIs(type(result), subject.SequentialResponseConstructionRequired)
        self.assertEqual(result.challenge_id, _CHALLENGE_ID)
        self.assertEqual(result.invocation_id, _INVOCATION_ID)
        self.assertEqual(result.job_id, _JOB_ID)
        self.assertEqual(result.run_id, _RUN_ID)
        self.assertEqual(result.delegation_id, _DELEGATION_ID)
        self.assertFalse(hasattr(result, "response"))
        self.assertNotIn("PRIVATE_RESPONSE_SENTINEL", repr(result))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaisesRegex(TypeError, "marker is unavailable"),
            ):
                operation(result)

    def test_read_or_identity_exception_becomes_lifecycle_absent_unknown(self) -> None:
        execution = _execution()
        with patch.object(
            subject,
            "_strictly_read_sequential_execution_evidence",
            side_effect=_PrivateBaseException("PRIVATE_READBACK_SENTINEL"),
        ):
            result = subject.project_sequential_response_construction_execution_result(
                inspection_reader=_INSPECTION_READER,
                consumed_challenge=_challenge("consumed"),
                execution=execution,
            )

        self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
        self.assertEqual(
            result.to_payload(),
            _expected_payload(
                state="outcome_unknown",
                reason_code="outcome_unknown",
                lifecycle_present=False,
            ),
        )
        self.assertNotIn("PRIVATE_READBACK_SENTINEL", repr(result))

    def test_uncorrelated_evidence_cannot_invent_lifecycle_identity(self) -> None:
        evidence = _evidence(
            state="failed",
            reason_code="worker_failed",
            job_id="00000000-0000-4000-8000-000000000999",
        )

        result = self._project(evidence)

        self.assertIs(type(result), AgentRunSequentialResponseConstructionCommandResult)
        self.assertFalse(result.lifecycle_present)
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(result.challenge_id)

    def _project(
        self,
        evidence: _SequentialExecutionStrictReadbackEvidence,
    ) -> (
        AgentRunSequentialResponseConstructionCommandResult
        | subject.SequentialResponseConstructionRequired
    ):
        execution = _execution()
        with patch.object(
            subject,
            "_strictly_read_sequential_execution_evidence",
            return_value=evidence,
        ) as strict_read:
            result = subject.project_sequential_response_construction_execution_result(
                inspection_reader=_INSPECTION_READER,
                consumed_challenge=_challenge("consumed"),
                execution=execution,
            )
        strict_read.assert_called_once_with(
            inspection_reader=_INSPECTION_READER,
            invocation_id=_INVOCATION_ID,
            memory_mode="bound",
            execution=execution,
        )
        return result


def _challenge(state: str) -> SequentialRunResponseConstructionSupervisedChallenge:
    payload = dict(_v2_challenge().payload)
    updates = {
        "prepared": {},
        "expired": {
            "state": "expired",
            "state_changed_at": "2026-07-26T12:05:00Z",
            "invalidation_code": "expired",
        },
        "denied": {
            "state": "invalidated",
            "state_changed_at": "2026-07-26T12:00:01Z",
            "invalidation_code": "presenter_denied",
        },
        "consumed": {
            "state": "consumed",
            "state_changed_at": "2026-07-26T12:00:02Z",
            "approved_at": "2026-07-26T12:00:01Z",
            "consumed_at": "2026-07-26T12:00:02Z",
            "job_id": _JOB_ID,
            "run_id": _RUN_ID,
            "delegation_id": _DELEGATION_ID,
        },
    }
    try:
        payload.update(updates[state])
    except KeyError:
        raise AssertionError("unsupported challenge fixture state") from None
    return SequentialRunResponseConstructionSupervisedChallenge(payload)


def _invalidated_challenge(
    invalidation_code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    payload = dict(_v2_challenge().payload)
    payload.update(
        {
            "state": "invalidated",
            "state_changed_at": "2026-07-26T12:00:01Z",
            "invalidation_code": invalidation_code.value,
        }
    )
    return SequentialRunResponseConstructionSupervisedChallenge(payload)


def _assert_sanitized_exception(
    test_case: unittest.TestCase,
    exception: BaseException,
    *forbidden: object,
) -> None:
    test_case.assertIsNone(exception.__cause__)
    test_case.assertIsNone(exception.__context__)

    pending: list[object] = [exception, *exception.args]
    traceback = exception.__traceback__
    while traceback is not None:
        frame = traceback.tb_frame
        if frame.f_globals.get("__name__") == subject.__name__:
            pending.extend(frame.f_locals.values())
        traceback = traceback.tb_next

    seen: set[int] = set()
    while pending:
        value = pending.pop()
        if any(value is item for item in forbidden):
            test_case.fail("sanitized projection exception retained a private canary")
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        if isinstance(value, BaseException):
            pending.extend(value.args)
            if value.__cause__ is not None:
                pending.append(value.__cause__)
            if value.__context__ is not None:
                pending.append(value.__context__)
        elif isinstance(value, Mapping):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend(value)


def _execution() -> SequentialAgentRunExecutionResult:
    value = object.__new__(SequentialAgentRunExecutionResult)
    object.__setattr__(value, "state", "outcome_unknown")
    object.__setattr__(value, "reason_code", "worker_custody_unproven")
    object.__setattr__(value, "job_id", _JOB_ID)
    object.__setattr__(value, "run_id", _RUN_ID)
    object.__setattr__(value, "response", None)
    object.__setattr__(value, "terminalization", None)
    object.__setattr__(value, "observation", None)
    object.__setattr__(value, "_cancellation_continuation", None)
    return value


def _evidence(
    *,
    state: str,
    reason_code: str | None,
    lifecycle_present: bool = True,
    job_id: str = _JOB_ID,
    lane: str = "disabled",
    resource_quarantined: bool = False,
    response: AgentRunSequentialResponse | None = None,
) -> _SequentialExecutionStrictReadbackEvidence:
    return _SequentialExecutionStrictReadbackEvidence(
        state=state,
        lifecycle_present=lifecycle_present,
        invocation_id=_INVOCATION_ID if lifecycle_present else None,
        job_id=job_id if lifecycle_present else None,
        run_id=_RUN_ID if lifecycle_present else None,
        delegation_id=_DELEGATION_ID if lifecycle_present else None,
        reason_code=reason_code,
        resource_quarantined=(resource_quarantined if lifecycle_present else False),
        response=response,
        observation_lane_state=lane if lifecycle_present else None,
    )


def _response(text: str) -> AgentRunSequentialResponse:
    return AgentRunSequentialResponse(
        {
            "schema_id": "agent.run.sequential.response.v1",
            "schema_version": 1,
            "job_id": _JOB_ID,
            "run_id": _RUN_ID,
            "move_count": 1,
            "final_move_id": _FINAL_MOVE_ID,
            "output": [{"type": "text", "text": text}],
        }
    )


def _expected_payload(
    *,
    state: str,
    reason_code: str,
    lifecycle_present: bool,
    pair_present: bool = False,
    lane: str | None = None,
    resource_quarantined: bool = False,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.command_result.v2",
        "schema_version": 2,
        "state": state,
        "lifecycle_present": lifecycle_present,
        "challenge_id": _CHALLENGE_ID if lifecycle_present or pair_present else None,
        "invocation_id": _INVOCATION_ID if lifecycle_present or pair_present else None,
        "job_id": _JOB_ID if lifecycle_present else None,
        "run_id": _RUN_ID if lifecycle_present else None,
        "delegation_id": _DELEGATION_ID if lifecycle_present else None,
        "reason_code": reason_code,
        "duplicate_state": None,
        "resource_quarantined": resource_quarantined,
        "disclosure_disposition": "not_applicable",
        "disclosure": None,
        "observation_lane_state": lane if lifecycle_present else None,
    }


if __name__ == "__main__":
    unittest.main()
