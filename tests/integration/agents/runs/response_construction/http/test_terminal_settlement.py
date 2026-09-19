from __future__ import annotations

import unittest
from collections.abc import Mapping
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AgentRunSequentialPublicResponseDisclosure,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
)
from tests.integration.agents.runs.sequential.http.test_live_execution import (
    _Classifier,
    _composite,
    _start_result,
)

_CANARY = "selected-v2-terminal-disclosure-canary"


class SequentialResponseConstructionHttpTerminalSettlementTests(unittest.TestCase):
    def test_exact_v2_success_settles_once_without_retaining_disclosure(self) -> None:
        settlement = _TerminalSettlement()
        identity = _identity()
        settlement._publish_response_construction(_success(identity), identity=identity)

        outcome = settlement.wait()
        assert outcome is not None
        self.assertIs(
            outcome.state,
            AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        )
        self.assertEqual(
            (outcome.job_id, outcome.run_id, outcome.delegation_id),
            (identity.job_id, identity.run_id, identity.delegation_id),
        )
        self.assertFalse(_reaches_text(settlement, _CANARY))

        with self.assertRaises(RuntimeError):
            settlement._publish_response_construction(_success(identity), identity=identity)
        self.assertIs(settlement.wait(), outcome)

    def test_cross_family_and_identity_mismatch_are_fixed_and_do_not_settle(self) -> None:
        settlement = _TerminalSettlement()
        identity = _identity()
        with self.assertRaises(ValueError):
            settlement._publish_response_construction(  # type: ignore[arg-type]
                _start_result(),
                identity=identity,
            )
        self.assertIsNone(settlement._outcome)
        self.assertFalse(settlement._settled)

        other = SequentialHttpConsumedRunIdentity(
            challenge_id=_id(99),
            invocation_id=identity.invocation_id,
            job_id=identity.job_id,
            run_id=identity.run_id,
            delegation_id=identity.delegation_id,
            memory_mode=identity.memory_mode,
        )
        try:
            settlement._publish_response_construction(_success(identity), identity=other)
        except ValueError as error:
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            traceback = error.__traceback__
            while traceback is not None:
                if traceback.tb_frame.f_globals.get("__name__", "").endswith("http_live_execution"):
                    self.assertNotIn(_CANARY, repr(traceback.tb_frame.f_locals))
                traceback = traceback.tb_next
        else:
            self.fail("mismatched v2 settlement unexpectedly published")
        self.assertIsNone(settlement._outcome)
        self.assertFalse(settlement._settled)

    def test_existing_v1_publish_still_excludes_the_v2_publisher(self) -> None:
        settlement = _TerminalSettlement()
        settlement.publish(_start_result())
        with self.assertRaises(RuntimeError):
            settlement._publish_response_construction(_success(_identity()), identity=_identity())

    def test_v2_cancellation_settlement_unblocks_only_after_exact_publish(self) -> None:
        identity = _identity()
        settlement = _TerminalSettlement()
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        composite = _composite(
            control=control,
            classifier=_Classifier(SequentialHttpDurableMetadataState.CANCELLED),
            settlement=settlement,
        )
        command = SequentialHttpCancellationCommand(
            job_id=identity.job_id,
            run_id=identity.run_id,
            expected_delegation_revision=7,
        )
        effect_returned = Event()
        completed = Event()
        results = []

        def cancel_effect(**_kwargs):
            effect_returned.set()
            return SequentialCancellationResult(
                state="revoked",
                reason_code="operator_cancelled",
                delegation_revision=8,
            )

        def run_cancel() -> None:
            results.append(composite.cancel(command))
            completed.set()

        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            side_effect=cancel_effect,
        ):
            worker = Thread(target=run_cancel)
            worker.start()
            self.assertTrue(effect_returned.wait(timeout=2))
            self.assertFalse(completed.wait(timeout=0.05))
            settlement._publish_response_construction(_cancelled(identity), identity=identity)
            self.assertTrue(completed.wait(timeout=2))
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(results), 1)
        self.assertIs(results[0].state, AgentRunSequentialCommandResultState.CANCELLED)


def _identity() -> SequentialHttpConsumedRunIdentity:
    return SequentialHttpConsumedRunIdentity(
        challenge_id=_id(1),
        invocation_id=_id(2),
        job_id=_id(3),
        run_id=_id(4),
        delegation_id=_id(5),
        memory_mode="disabled",
    )


def _success(
    identity: SequentialHttpConsumedRunIdentity,
) -> AgentRunSequentialResponseConstructionCommandResult:
    disclosure = AgentRunSequentialPublicResponseDisclosure(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "blocks": [{"type": "text", "text": _CANARY}],
        }
    )
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        lifecycle_present=True,
        challenge_id=identity.challenge_id,
        invocation_id=identity.invocation_id,
        job_id=identity.job_id,
        run_id=identity.run_id,
        delegation_id=identity.delegation_id,
        reason_code=None,
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
        disclosure=disclosure,
        observation_lane_state=AgentRunSequentialObservationLaneState.DISABLED,
    )


def _cancelled(
    identity: SequentialHttpConsumedRunIdentity,
) -> AgentRunSequentialResponseConstructionCommandResult:
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=AgentRunSequentialResponseConstructionCommandResultState.CANCELLED,
        lifecycle_present=True,
        challenge_id=identity.challenge_id,
        invocation_id=identity.invocation_id,
        job_id=identity.job_id,
        run_id=identity.run_id,
        delegation_id=identity.delegation_id,
        reason_code="operator_cancelled",
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        disclosure=None,
        observation_lane_state=AgentRunSequentialObservationLaneState.DISABLED,
    )


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _reaches_text(
    value: object,
    needle: str,
    *,
    depth: int = 0,
    seen: set[int] | None = None,
) -> bool:
    if isinstance(value, str | bytes):
        return needle in (value.decode(errors="ignore") if isinstance(value, bytes) else value)
    if depth > 8 or value is None or isinstance(value, int | float | bool):
        return False
    visited = set() if seen is None else seen
    identity = id(value)
    if identity in visited:
        return False
    visited.add(identity)
    if isinstance(value, Mapping):
        children = (*value.keys(), *value.values())
    elif isinstance(value, list | tuple | set | frozenset):
        children = tuple(value)
    else:
        slots = getattr(type(value), "__slots__", ())
        names = (slots,) if isinstance(slots, str) else slots
        children = tuple(
            getattr(value, name) for name in names if isinstance(name, str) and hasattr(value, name)
        )
    return any(_reaches_text(child, needle, depth=depth + 1, seen=visited) for child in children)


if __name__ == "__main__":
    unittest.main()
