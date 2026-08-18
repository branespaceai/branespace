from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    memory_bound_preparation as memory_preparation_module,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_memory_preparation_handoff as memory_handoff_module,
)
from branespace.app.services.agent_runs.sequential.initial_memory_owner import (
    SequentialMemoryPrebindingAdmissionCustody,
)
from branespace.app.services.agent_runs.sequential.memory_bound_preparation import (
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agent_runs.sequential.preparation_surface import (
    _LOCAL_CLI_SURFACE,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge import (
    _prepare_local_cli_sequential_run_response_construction_initial_challenge,
    _present_and_approve_local_cli_sequential_response_construction_run,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_contracts import (
    PreparedLocalCliSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
    SequentialRunResponseConstructionInitialChallengeState,
    _open_approved_sequential_response_construction_initial_challenge,
)
from branespace.app.services.agent_runs.sequential.response_construction_preparation_owner import (
    SequentialRunResponseConstructionPreparationState,
)
from branespace.app.services.plugin_runtime import computer_mounts as computer_mounts_module
from tests.integration.agents.runs.test_sequential_response_construction_preparation import (
    _HANDLER_SOURCE,
    _PRIVATE_GOAL,
    _prepare,
)
from tests.support.agents.sequential_runtime import (
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    sequential_runtime_fixture,
)


class _DenyingTerminal:
    def __enter__(self) -> _DenyingTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        del display_bytes, expected_phrase
        return False


class SequentialResponseConstructionPreparationAttemptTests(unittest.TestCase):
    def test_outer_constructor_deposit_interrupt_remains_attempt_owned(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_deposit = memory_handoff_module._deposit_response_construction_memory_outer_source_from_constructor
            captured: list[object] = []

            def deposit_then_interrupt(*args: object, **values: object) -> bool:
                deposited = exact_deposit(*args, **values)
                captured.append(values["outer"])
                if deposited:
                    raise KeyboardInterrupt
                return deposited

            with patch.object(
                memory_handoff_module,
                "_deposit_response_construction_memory_outer_source_from_constructor",
                side_effect=deposit_then_interrupt,
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            self.assertEqual(
                captured[0]._AgentRunSequentialMemoryOuterPrebinding__state,
                "revoked",
            )

    def test_nested_memory_publication_interrupt_remains_attempt_owned(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_publish = memory_preparation_module._publish_response_construction_memory_preparation_from_source
            captured: list[_SequentialBoundMemoryPreparation] = []

            def publish_then_interrupt(*args: object, **values: object) -> bool:
                published = exact_publish(*args, **values)  # type: ignore[arg-type]
                captured.append(values["preparation"])  # type: ignore[arg-type]
                if published:
                    raise KeyboardInterrupt
                return published

            with patch.object(
                memory_preparation_module,
                "_publish_response_construction_memory_preparation_from_source",
                side_effect=publish_then_interrupt,
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]._state, "revoked")
            self.assertEqual(captured[0]._owned, [])

    def test_memory_initial_owner_publication_interrupt_is_revoked(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_publish = memory_preparation_module._publish_response_construction_memory_initial_owner_from_source
            captured: list[object] = []

            def publish_then_interrupt(*args: object, **values: object) -> bool:
                published = exact_publish(*args, **values)  # type: ignore[arg-type]
                captured.append(values["owner"])
                if published:
                    raise KeyboardInterrupt
                return published

            with patch.object(
                memory_preparation_module,
                "_publish_response_construction_memory_initial_owner_from_source",
                side_effect=publish_then_interrupt,
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]._state, "revoked")

    def test_memory_initial_owner_constructor_deposit_interrupt_is_revoked(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_deposit = (
                memory_handoff_module._deposit_response_construction_memory_initial_owner_from_mint
            )
            captured: list[object] = []

            def deposit_then_interrupt(*args: object, **values: object) -> bool:
                deposited = exact_deposit(*args, **values)
                captured.append(values["owner"])
                if deposited:
                    raise KeyboardInterrupt
                return deposited

            with patch.object(
                memory_handoff_module,
                "_deposit_response_construction_memory_initial_owner_from_mint",
                side_effect=deposit_then_interrupt,
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]._state, "revoked")

    def test_generation_fence_claim_return_interrupt_releases_source_fence(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_claim = SequentialMemoryPrebindingAdmissionCustody._claim_finalized_pair_for_response_construction
            captured: list[object] = []

            def claim_then_interrupt(
                custody: SequentialMemoryPrebindingAdmissionCustody,
                **values: object,
            ):
                fence, receipt = exact_claim(custody, **values)
                del receipt
                captured.append(fence)
                raise KeyboardInterrupt

            with patch.object(
                SequentialMemoryPrebindingAdmissionCustody,
                "_claim_finalized_pair_for_response_construction",
                new=claim_then_interrupt,
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            with self.assertRaises(RuntimeError):
                captured[0]._require_active()

    def test_memory_cleanup_failure_keeps_same_attempt_retryable(self) -> None:
        with self._fixture(memory_mode="bound") as fixture:
            exact_publish = memory_preparation_module._publish_response_construction_memory_preparation_from_source
            exact_revoke = _SequentialBoundMemoryPreparation._revoke_for_response_construction_preparation_handoff
            failed_once = False

            def publish_then_interrupt(*args: object, **values: object) -> bool:
                published = exact_publish(*args, **values)  # type: ignore[arg-type]
                if published:
                    raise KeyboardInterrupt
                return published

            def revoke_once_then_exact(
                preparation: _SequentialBoundMemoryPreparation,
            ) -> None:
                nonlocal failed_once
                if not failed_once:
                    failed_once = True
                    raise KeyboardInterrupt
                exact_revoke(preparation)

            with (
                patch.object(
                    memory_preparation_module,
                    "_publish_response_construction_memory_preparation_from_source",
                    side_effect=publish_then_interrupt,
                ),
                patch.object(
                    _SequentialBoundMemoryPreparation,
                    "_revoke_for_response_construction_preparation_handoff",
                    new=revoke_once_then_exact,
                ),
            ):
                invocation = _prepare(
                    fixture,
                    provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
                    memory_mode="bound",
                )
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.CLEANUP_REQUIRED,
            )
            self.assertEqual(invocation.attempt._state, "cleanup_pending")
            self.assertIsNotNone(invocation.attempt._memory_handoff)
            invocation.attempt.settle_cleanup()
            self.assertEqual(invocation.attempt._state, "cleaned")

    def test_catalog_publication_interrupt_revokes_or_quarantines_exact_raw(self) -> None:
        with self._fixture() as fixture:
            exact_publish = computer_mounts_module._publish_prepared_computer_resource_from_catalog
            captured: list[object] = []

            def publish_then_interrupt(*args: object, **values: object) -> bool:
                published = exact_publish(*args, **values)  # type: ignore[arg-type]
                captured.append(values["preparation"])
                if published:
                    raise KeyboardInterrupt
                return published

            with patch.object(
                computer_mounts_module,
                "_publish_prepared_computer_resource_from_catalog",
                side_effect=publish_then_interrupt,
            ):
                invocation = _prepare(fixture)
            self.assertIs(
                invocation.state,
                SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
            )
            self.assertEqual(invocation.attempt._state, "cleaned")
            self.assertEqual(len(captured), 1)
            raw = captured[0]
            catalog = fixture.mounted_runtime.computer_resources
            self.assertIsNot(catalog._preparations.get(id(raw)), raw)

    def test_registration_ack_requires_transferred_and_resumes_cleanup(self) -> None:
        with self._fixture() as fixture:
            invocation = _prepare(fixture)
            prepared = invocation.attempt.claim_prepared()
            registration = prepared._claim_for_initial_challenge(surface=_LOCAL_CLI_SURFACE)
            with self.assertRaisesRegex(RuntimeError, "preparation attempt is unavailable"):
                invocation.attempt.acknowledge_registration(
                    prepared=prepared,
                    registration=registration,
                )
            self.assertEqual(invocation.attempt._state, "prepared_claimed")
            self.assertEqual(registration._state, "ready")

            initial = _prepare_local_cli_sequential_run_response_construction_initial_challenge(
                registration_custody=registration,
            )
            self.assertIs(
                initial.state,
                SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
            )
            self.assertIs(
                type(initial.prepared),
                PreparedLocalCliSequentialResponseConstructionRun,
            )
            invocation.attempt.settle_cleanup()
            self.assertEqual(invocation.attempt._state, "acknowledged")
            invocation.attempt.acknowledge_registration(
                prepared=prepared,
                registration=registration,
            )
            self.assertEqual(invocation.attempt._state, "acknowledged")
            self.assertIsNone(invocation.attempt._prepared)
            self.assertIsNone(invocation.attempt._memory_handoff)
            self.assertIsNone(invocation.attempt._computer_handoff)

            with patch(
                "branespace.app.services.agent_runs.sequential."
                "response_construction_initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DenyingTerminal(),
            ):
                denied = _present_and_approve_local_cli_sequential_response_construction_run(
                    initial.prepared,  # type: ignore[arg-type]
                    approved_destination=(
                        _open_approved_sequential_response_construction_initial_challenge()
                    ),
                )
            self.assertIs(
                denied.state,
                SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
            )

    @staticmethod
    def _fixture(*, memory_mode: str = "disabled"):
        temporary = tempfile.TemporaryDirectory()
        return _NestedFixtureContext(temporary=temporary, memory_mode=memory_mode)


class _NestedFixtureContext:
    def __init__(
        self,
        *,
        temporary: tempfile.TemporaryDirectory[str],
        memory_mode: str,
    ) -> None:
        self._temporary = temporary
        self._fixture_context = sequential_runtime_fixture(
            Path(temporary.name),
            handler_source=_HANDLER_SOURCE,
            goal_text=_PRIVATE_GOAL,
            memory_mode=memory_mode,
            with_response_construction_provider=True,
        )

    def __enter__(self):
        return self._fixture_context.__enter__()

    def __exit__(self, *values: object) -> None:
        try:
            self._fixture_context.__exit__(*values)
        finally:
            self._temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
