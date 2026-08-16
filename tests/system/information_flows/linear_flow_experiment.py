"""Shared linear evaluator for package-excluded information-flow experiments.

This is a test helper, not a kernel executor or a production contract.  It
exists only after two distinct subjects demonstrated the same one-dimensional
evaluation mechanics.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

_INTERNAL_FAILURE_REASONS = frozenset(
    {
        "source_result_invalid",
        "source_capture_invalid",
        "operator_result_invalid",
    }
)


class FlowGateVerdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class FlowEvaluationFailure(ValueError):
    """One fixed test-owned validation outcome, never a participant error."""

    def __init__(self, reason_code: str) -> None:
        if reason_code not in _INTERNAL_FAILURE_REASONS:
            raise ValueError("linear_flow_failure_reason_invalid")
        self.reason_code = reason_code
        super().__init__(reason_code)


@dataclass(frozen=True, slots=True)
class LinearFlowStage[SubjectT]:
    ordinal: int
    stage_id: str
    operator_id: str
    transform: Callable[[SubjectT], SubjectT] = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class LinearFlowStageOutcome:
    ordinal: int
    stage_id: str
    operator_id: str
    status: str
    input_generation: int
    output_generation: int | None


@dataclass(frozen=True, slots=True, repr=False)
class LinearFlowResult[SubjectT]:
    state: str
    reason_code: str | None
    released_subject: SubjectT | None
    final_generation: int | None
    stage_outcomes: tuple[LinearFlowStageOutcome, ...]

    def __repr__(self) -> str:
        return (
            "<test linear flow result "
            f"state={self.state} reason={self.reason_code!r} "
            f"stages={len(self.stage_outcomes)}>"
        )


class PreparedLinearFlow[SubjectT]:
    """One-shot X0 -> ... -> Xn evaluation followed by one mandatory gate."""

    __slots__ = "_claimed", "_exact_subject_type", "_gate", "_source", "_stages"

    def __init__(
        self,
        *,
        source: Callable[[], SubjectT],
        stages: tuple[LinearFlowStage[SubjectT], ...],
        gate: Callable[[SubjectT], FlowGateVerdict],
        exact_subject_type: type[SubjectT],
    ) -> None:
        self._source = source
        self._stages = stages
        self._gate = gate
        self._exact_subject_type = exact_subject_type
        self._claimed = False

    def evaluate(self) -> LinearFlowResult[SubjectT]:
        if self._claimed:
            raise RuntimeError("linear_flow_already_evaluated")
        self._claimed = True
        try:
            current = self._source()
        except FlowEvaluationFailure as failure:
            return self._withheld(failure.reason_code)
        except Exception:
            return self._withheld("source_failed")
        if type(current) is not self._exact_subject_type:
            return self._withheld("source_result_invalid")

        generation = 0
        outcomes: list[LinearFlowStageOutcome] = []
        for stage in self._stages:
            try:
                replacement = stage.transform(current)
            except FlowEvaluationFailure as failure:
                outcomes.append(self._stage_failure(stage, generation))
                return self._withheld(failure.reason_code, outcomes)
            except Exception:
                outcomes.append(self._stage_failure(stage, generation))
                return self._withheld("operator_failed", outcomes)
            if type(replacement) is not self._exact_subject_type:
                outcomes.append(self._stage_failure(stage, generation))
                return self._withheld("operator_result_invalid", outcomes)
            outcomes.append(
                LinearFlowStageOutcome(
                    ordinal=stage.ordinal,
                    stage_id=stage.stage_id,
                    operator_id=stage.operator_id,
                    status="succeeded",
                    input_generation=generation,
                    output_generation=generation + 1,
                )
            )
            current = replacement
            generation += 1

        try:
            verdict = self._gate(current)
        except Exception:
            return self._withheld("gate_failed", outcomes, generation)
        if type(verdict) is not FlowGateVerdict:
            return self._withheld("gate_result_invalid", outcomes, generation)
        if verdict is FlowGateVerdict.DENY:
            return self._withheld("gate_denied", outcomes, generation)
        if verdict is FlowGateVerdict.REQUIRE_APPROVAL:
            return self._withheld("gate_requires_approval", outcomes, generation)
        return LinearFlowResult(
            state="released",
            reason_code=None,
            released_subject=current,
            final_generation=generation,
            stage_outcomes=tuple(outcomes),
        )

    @staticmethod
    def _stage_failure(
        stage: LinearFlowStage[SubjectT],
        generation: int,
    ) -> LinearFlowStageOutcome:
        return LinearFlowStageOutcome(
            ordinal=stage.ordinal,
            stage_id=stage.stage_id,
            operator_id=stage.operator_id,
            status="failed",
            input_generation=generation,
            output_generation=None,
        )

    @staticmethod
    def _withheld(
        reason_code: str,
        outcomes: list[LinearFlowStageOutcome] | None = None,
        final_generation: int | None = None,
    ) -> LinearFlowResult[SubjectT]:
        return LinearFlowResult(
            state="withheld",
            reason_code=reason_code,
            released_subject=None,
            final_generation=final_generation,
            stage_outcomes=tuple(outcomes or ()),
        )
