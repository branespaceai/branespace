from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    _prepare_local_cli_sequential_run_response_construction_initial_challenge,
    _present_and_approve_local_cli_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    PreparedLocalCliSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
    SequentialRunResponseConstructionInitialChallengeState,
    _open_approved_sequential_response_construction_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.memory import (
    preparation_handoff as memory_handoff_module,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    SequentialRunResponseConstructionPreparationState,
)
from branespace.app.services.agents.runs.sequential.memory.preparation import (
    bound_preparation as memory_preparation_module,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialMemoryPrebindingAdmissionCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
)
from branespace.app.services.extensions.runtime.computer import (
    computer_mounts as computer_mounts_module,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _HANDLER_SOURCE,
    _PRIVATE_GOAL,
    _prepare,
)
from tests.support.agents.sequential.runtime import (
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


@contextmanager
def _fixture(*, memory_mode: str = "disabled"):
    with (
        tempfile.TemporaryDirectory() as temporary,
        sequential_runtime_fixture(
            Path(temporary),
            handler_source=_HANDLER_SOURCE,
            goal_text=_PRIVATE_GOAL,
            memory_mode=memory_mode,
            with_response_construction_provider=True,
        ) as fixture,
    ):
        yield fixture


def _prepare_bound(fixture):
    return _prepare(
        fixture,
        provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
        memory_mode="bound",
    )


class SequentialResponseConstructionPreparationAttemptTests(unittest.TestCase):
    def _assert_single_interruption(self, invocation, captured) -> None:
        self.assertIs(
            invocation.state,
            SequentialRunResponseConstructionPreparationState.UNAVAILABLE,
        )
        self.assertEqual(invocation.attempt._state, "cleaned")
        self.assertEqual(len(captured), 1)

    def _interrupt_publication(self, fixture, module, name: str, field: str, *, prepare):
        publish = getattr(module, name)
        captured: list[object] = []

        def publish_then_interrupt(*args: object, **values: object) -> bool:
            published = publish(*args, **values)
            captured.append(values[field])
            if published:
                raise KeyboardInterrupt
            return published

        with patch.object(module, name, side_effect=publish_then_interrupt):
            invocation = prepare(fixture)
        self._assert_single_interruption(invocation, captured)
        return captured[0]

    def test_outer_constructor_deposit_interrupt_remains_attempt_owned(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
            outer = self._interrupt_publication(
                fixture,
                memory_handoff_module,
                "_deposit_response_construction_memory_outer_source_from_constructor",
                "outer",
                prepare=_prepare_bound,
            )
            self.assertEqual(
                outer._AgentRunSequentialMemoryOuterPrebinding__state,
                "revoked",
            )

    def test_nested_memory_publication_interrupt_remains_attempt_owned(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
            preparation = self._interrupt_publication(
                fixture,
                memory_preparation_module,
                "_publish_response_construction_memory_preparation_from_source",
                "preparation",
                prepare=_prepare_bound,
            )
            self.assertEqual(preparation._state, "revoked")
            self.assertEqual(preparation._owned, [])

    def test_memory_initial_owner_publication_interrupt_is_revoked(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
            owner = self._interrupt_publication(
                fixture,
                memory_preparation_module,
                "_publish_response_construction_memory_initial_owner_from_source",
                "owner",
                prepare=_prepare_bound,
            )
            self.assertEqual(owner._state, "revoked")

    def test_memory_initial_owner_constructor_deposit_interrupt_is_revoked(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
            owner = self._interrupt_publication(
                fixture,
                memory_handoff_module,
                "_deposit_response_construction_memory_initial_owner_from_mint",
                "owner",
                prepare=_prepare_bound,
            )
            self.assertEqual(owner._state, "revoked")

    def test_generation_fence_claim_return_interrupt_releases_source_fence(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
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
                invocation = _prepare_bound(fixture)
            self._assert_single_interruption(invocation, captured)
            with self.assertRaises(RuntimeError):
                captured[0]._require_active()

    def test_memory_cleanup_failure_keeps_same_attempt_retryable(self) -> None:
        with _fixture(memory_mode="bound") as fixture:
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
                invocation = _prepare_bound(fixture)
            try:
                self.assertIs(
                    invocation.state,
                    SequentialRunResponseConstructionPreparationState.CLEANUP_REQUIRED,
                )
                self.assertEqual(invocation.attempt._state, "cleanup_pending")
                self.assertIsNotNone(invocation.attempt._memory_handoff)
            finally:
                invocation.attempt.settle_cleanup()
            self.assertEqual(invocation.attempt._state, "cleaned")

    def test_catalog_publication_interrupt_revokes_or_quarantines_exact_raw(self) -> None:
        with _fixture() as fixture:
            raw = self._interrupt_publication(
                fixture,
                computer_mounts_module,
                "_publish_prepared_computer_resource_from_catalog",
                "preparation",
                prepare=_prepare,
            )
            catalog = fixture.mounted_runtime.computer_resources
            self.assertIsNot(catalog._preparations.get(id(raw)), raw)

    def test_registration_ack_requires_transferred_and_resumes_cleanup(self) -> None:
        with _fixture() as fixture, ExitStack() as challenge:
            invocation = _prepare(fixture)
            try:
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
                if type(initial.prepared) is PreparedLocalCliSequentialResponseConstructionRun:
                    challenge.callback(self._assert_denied, initial.prepared)
                self.assertIs(
                    initial.state,
                    SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
                )
                self.assertIs(
                    type(initial.prepared),
                    PreparedLocalCliSequentialResponseConstructionRun,
                )
            finally:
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

    def _assert_denied(self, prepared: PreparedLocalCliSequentialResponseConstructionRun) -> None:
        with patch(
            "branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter.open_local_computer_execution_controlling_terminal",
            return_value=_DenyingTerminal(),
        ):
            denied = _present_and_approve_local_cli_sequential_response_construction_run(
                prepared,
                approved_destination=(
                    _open_approved_sequential_response_construction_initial_challenge()
                ),
            )
        self.assertIs(
            denied.state,
            SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
        )


if __name__ == "__main__":
    unittest.main()
