from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from branespace.app.server.features.agents.agent_sessions.composition import AgentSessionWorker
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)


class RetainedSequentialDispatchTests(unittest.TestCase):
    def test_recorded_only_conversation_profiles_fail_before_any_dispatch(self) -> None:
        recorded_only = tuple(
            sorted(
                AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
                - AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES
            )
        )
        self.assertEqual(len(recorded_only), 7)
        service = _RetainedProfileService()
        command = _UnexpectedCommand()
        sequential_runner = _UnexpectedSequentialRunner()
        worker = AgentSessionWorker(
            service=service,  # type: ignore[arg-type]
            command=command,  # type: ignore[arg-type]
            sequential_runner=sequential_runner,  # type: ignore[arg-type]
            authority_scope="app_home:/tmp/retained-profile-test",
            generation_id="10000000-0000-4000-8000-000000000001",
            poll_seconds=0.01,
        )

        async def exercise() -> None:
            for ordinal, execution_profile in enumerate(recorded_only, start=1):
                claimed = SimpleNamespace(
                    conversation_id=f"20000000-0000-4000-8000-{ordinal:012d}",
                    turn_id=f"30000000-0000-4000-8000-{ordinal:012d}",
                    execution_profile=execution_profile,
                )
                await worker._execute_claim(claimed)  # type: ignore[arg-type]

        asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 0)
        self.assertEqual(len(service.failures), len(recorded_only))
        self.assertEqual(
            {failure["reason_code"] for failure in service.failures},
            {"retained_sequential_profile"},
        )
        self.assertTrue(all(not failure["outcome_unknown"] for failure in service.failures))

    def test_generic_live_profiles_do_not_enter_the_conversation_runner(self) -> None:
        conversation_live = {
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        }
        generic_live = tuple(
            sorted(AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES - conversation_live)
        )
        self.assertEqual(len(generic_live), 2)
        service = _RetainedProfileService()
        command = _UnexpectedCommand()
        sequential_runner = _UnexpectedSequentialRunner()
        worker = AgentSessionWorker(
            service=service,  # type: ignore[arg-type]
            command=command,  # type: ignore[arg-type]
            sequential_runner=sequential_runner,  # type: ignore[arg-type]
            authority_scope="app_home:/tmp/generic-profile-test",
            generation_id="10000000-0000-4000-8000-000000000001",
            poll_seconds=0.01,
        )

        async def exercise() -> None:
            for ordinal, execution_profile in enumerate(generic_live, start=1):
                claimed = SimpleNamespace(
                    conversation_id=f"40000000-0000-4000-8000-{ordinal:012d}",
                    turn_id=f"50000000-0000-4000-8000-{ordinal:012d}",
                    execution_profile=execution_profile,
                )
                await worker._execute_claim(claimed)  # type: ignore[arg-type]

        asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 0)
        self.assertEqual(len(service.failures), 2)
        self.assertEqual(
            {failure["reason_code"] for failure in service.failures},
            {"conversation_sequential_profile_unavailable"},
        )
        self.assertTrue(all(not failure["outcome_unknown"] for failure in service.failures))


class _RetainedProfileService:
    def __init__(self) -> None:
        self.failures: list[dict[str, object]] = []

    def read_submitted_request_blocks(self, **_kwargs):
        return ({"type": "text", "text": "Retained request."},)

    def settle_requested_cancellation(self, **_kwargs):
        return None

    def fail_turn(self, **kwargs):
        self.failures.append(dict(kwargs))
        return None


class _UnexpectedCommand:
    def __init__(self) -> None:
        self.invocation_count = 0

    def invoke(self, **_kwargs):
        self.invocation_count += 1
        raise AssertionError("recorded-only sequential profile reached one-move dispatch")


class _UnexpectedSequentialRunner:
    def __init__(self) -> None:
        self.invocation_count = 0

    def invoke(self, **_kwargs):
        self.invocation_count += 1
        raise AssertionError("recorded-only sequential profile reached sequential dispatch")


if __name__ == "__main__":
    unittest.main()
