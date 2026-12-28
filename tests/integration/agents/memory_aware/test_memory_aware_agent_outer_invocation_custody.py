from __future__ import annotations

import asyncio
import unittest
from contextlib import contextmanager, suppress
from threading import Thread

from branespace.app.services.agents.runs.memory_aware import (
    bindings as memory_aware_bindings,
)
from branespace.app.services.agents.runs.memory_aware.bindings import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
)
from branespace.app.services.agents.runs.memory_aware.execution import (
    _PreparedAgentRunMemoryAwareExecution,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.agents.memory_aware import outer as fixtures
from tests.support.agents.memory_aware.outer import _zero_lane_authority_scope


class MemoryAwareAgentOuterInvocationCustodyTests(unittest.TestCase):
    def test_quiescence_rejects_wrong_guard_owner_and_thread_fail_closed(self) -> None:
        for mismatch in ("guard", "owner", "thread"):
            with self.subTest(mismatch=mismatch), fixtures._outer_fixture() as fixture:
                prebinding, _binding, custody, execution_owner = _bound_custody(fixture)
                with _release_on_exit(custody):
                    guard = (
                        object()
                        if mismatch == "guard"
                        else memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD
                    )
                    owner = object() if mismatch == "owner" else execution_owner
                    raised: list[BaseException] = []

                    if mismatch == "thread":
                        worker = Thread(
                            target=_capture_quiescence,
                            args=(raised, custody, guard, owner),
                        )
                        worker.start()
                        worker.join(timeout=5)
                        self.assertFalse(worker.is_alive())
                    else:
                        _capture_quiescence(raised, custody, guard, owner)

                    self.assertEqual(len(raised), 1)
                    self.assertIs(type(raised[0]), _AgentRunMemoryAwareOuterPrebindingUnavailable)
                    self.assertEqual(_custody_state(custody), "revoked")
                    self.assertFalse(_runtime_scope(custody).active)
                    with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                        prebinding._revalidate_currentness()

    def test_runtime_stop_revokes_exact_custody_currentness(self) -> None:
        with fixtures._outer_fixture() as fixture:
            _, _, _, custody = _claim_custody(fixture)

            asyncio.run(fixture.mounted_runtime.stop())
            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
            ):
                custody._revalidate_currentness()

    def test_claim_and_handler_invocation_are_one_use_and_fail_closed(self) -> None:
        with fixtures._outer_fixture() as fixture:
            prebinding, binding, authority_scope, custody = _claim_custody(fixture)
            runtime_scope = _runtime_scope(custody)
            self.assertTrue(runtime_scope.active)

            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
            ):
                prebinding._claim_outer_invocation_custody(
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=_local_initiator(),
                )
            self.assertFalse(runtime_scope.active)
            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
            ):
                custody._revalidate_currentness()


def _local_initiator() -> AgentRunInitiator:
    return AgentRunInitiator.for_local_operator(command_origin=LOCAL_CLI_COMMAND_ORIGIN)


def _claim_custody(fixture: fixtures._Fixture):
    prebinding = fixtures._prepare(fixture)
    binding = fixtures._zero_lane_binding(fixture)
    authority_scope = _zero_lane_authority_scope(fixture, binding)
    custody = prebinding._claim_outer_invocation_custody(
        binding=binding,
        authority_scope=authority_scope,
        initiator=_local_initiator(),
    )
    return prebinding, binding, authority_scope, custody


def _bound_custody(fixture: fixtures._Fixture):
    prebinding, binding, _, custody = _claim_custody(fixture)
    execution_owner = object.__new__(_PreparedAgentRunMemoryAwareExecution)
    custody._bind_execution_owner(
        _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
        execution_owner=execution_owner,
    )
    return prebinding, binding, custody, execution_owner


@contextmanager
def _release_on_exit(custody):
    try:
        yield
    finally:
        with suppress(BaseException):
            custody._release()


def _runtime_scope(custody):
    return object.__getattribute__(
        custody,
        "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
    )


def _custody_state(custody) -> str:
    return object.__getattribute__(
        custody,
        "_AgentRunMemoryAwareOuterInvocationCustody__state",
    )


def _capture_quiescence(raised, custody, guard, owner) -> None:
    try:
        custody._quiesce_for_postterminal_observe(
            _guard=guard,
            execution_owner=owner,
        )
    except BaseException as exc:
        raised.append(exc)


if __name__ == "__main__":
    unittest.main()
