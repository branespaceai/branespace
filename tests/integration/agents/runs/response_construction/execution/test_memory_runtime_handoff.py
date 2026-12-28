from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from inspect import getsource
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.memory import (
    runtime_handoff as handoff_service,
)
from branespace.app.services.agents.runs.sequential.construction.memory.runtime_handoff import (
    _open_sequential_response_construction_memory_runtime_handoff,
)
from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
    _open_sequential_response_construction_prepared_execution_owner,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _PREPARATION_GUARD,
    _SequentialAgentRunExecutionCustody,
    _SequentialPreparedExecution,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
    _SequentialBoundMemoryPreparation,
)
from tests.integration.agents.runs.response_construction.preparation.test_memory_owner import (
    _arranged_bound,
    _run_custody,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault


@contextmanager
def _bound_memory(*, acknowledge_source: bool = True):
    with (
        tempfile.TemporaryDirectory() as temporary,
        _arranged_bound(Path(temporary), acknowledge_source=acknowledge_source) as arranged,
    ):
        yield arranged


def _interrupt_after(owner: object, method: str):
    original = getattr(type(owner), method)

    def complete_then_interrupt(instance: object, **values: object) -> None:
        original(instance, **values)
        raise KeyboardInterrupt

    return patch.object(type(owner), method, new=complete_then_interrupt)


def _fail_first_cleanup(owner: object, method: str, phase: str):
    original = getattr(type(owner), method)
    failed = False

    def cleanup(instance: object, **values: object) -> None:
        nonlocal failed
        if not failed:
            failed = True
            raise RuntimeError(phase)
        original(instance, **values)

    return patch.object(type(owner), method, new=cleanup)


def _claim_runtime(custody, session):
    destination = _open_sequential_response_construction_memory_runtime_handoff()
    custody._build_runtime_owners(  # noqa: SLF001
        session=session,
        vault=RecordingReadWriteVault(),
        destination=destination,
    )
    return destination, destination._claim()  # noqa: SLF001


@contextmanager
def _execution_transfer(arranged):
    custody, session = _run_custody(arranged)
    runtime_destination, runtime = _claim_runtime(custody, session)
    runtime_destination._acknowledge(runtime=runtime)  # noqa: SLF001
    currentness = runtime.currentness
    recall = runtime.recall_owner
    observe = runtime.observe_owner
    recall_revalidate = runtime.recall_revalidate
    recall_prepared = runtime._recall_prepared_owner  # noqa: SLF001
    observe_prepared = runtime._observe_prepared_owner  # noqa: SLF001
    fence = runtime._generation_fence  # noqa: SLF001
    execution_custody = _SequentialAgentRunExecutionCustody(
        prepared=_SequentialPreparedExecution(
            image_generation=None,
            web_search=None,
            app_home=arranged.base.app_home,
            plugin_source_roots=(),
            mounted_runtime=object(),
            runtime_scope=object(),
            session=session,
            worker=object(),
            semantic_input=object(),
            original_input=(),
            model=object(),
            computer_plan=object(),
            computer=object(),
            computer_process_gates=object(),
            currentness=object(),
            memory_currentness=currentness,
            memory_recall_owner=recall,
            memory_recall_revalidate=recall_revalidate,
            memory_observe_owner=observe,
        ),
        _guard=_PREPARATION_GUARD,
    )
    execution_destination = _open_sequential_response_construction_prepared_execution_owner(
        execution_custody
    )
    runtime._release_to_execution_custody(  # noqa: SLF001
        currentness=currentness,
        recall_owner=recall,
        observe_owner=observe,
        recall_revalidate=recall_revalidate,
        destination=execution_destination,
    )
    try:
        yield runtime, execution_custody, execution_destination, fence
    finally:
        recall._revoke_for_sequential_response_construction_cleanup(  # noqa: SLF001
            prepared_owner=recall_prepared,
            pair_currentness=currentness,
            require_owner_thread=True,
        )
        observe._revoke_for_sequential_response_construction_cleanup(  # noqa: SLF001
            prepared_owner=observe_prepared,
            pair_currentness=currentness,
            require_owner_thread=True,
        )
        fence._release_for_sequential_response_construction_cleanup()  # noqa: SLF001


class SequentialResponseConstructionMemoryRuntimeHandoffTests(unittest.TestCase):
    def test_outer_cleanup_excludes_late_transfer_and_retries_exact_fence(self) -> None:
        with _bound_memory(acknowledge_source=False) as arranged:
            admission = arranged.admission.initial_challenge_prebinding
            outer = admission._outer_prebinding  # noqa: SLF001
            fence, receipt = arranged.owner._source_generation_fence_for_preparation_ack()  # noqa: E501, SLF001
            with _fail_first_cleanup(
                fence, "_release_for_sequential_response_construction_cleanup", "fence"
            ):
                with self.assertRaises(RuntimeError):
                    outer._revoke_for_response_construction_preparation_handoff()  # noqa: SLF001
                with self.assertRaises(RuntimeError):
                    admission._acknowledge_response_construction_initial_owner_transfer(  # noqa: SLF001
                        fence=fence,
                        receipt=receipt,
                    )
                outer._revoke_for_response_construction_preparation_handoff()  # noqa: SLF001
            self.assertEqual(
                outer._AgentRunSequentialMemoryOuterPrebinding__state,  # noqa: SLF001
                "revoked",
            )

    def test_selected_preparation_cleanup_has_one_checked_definition(self) -> None:
        source = getsource(_SequentialBoundMemoryPreparation)
        self.assertEqual(
            source.count(
                "def _revoke_for_response_construction_preparation_handoff(self) -> None:"
            ),
            1,
        )

    def test_initial_source_retains_run_destination_across_completion_interrupt(self) -> None:
        with _bound_memory() as arranged:
            with (
                _interrupt_after(arranged.owner, "_clear_sensitive_fields"),
                self.assertRaises(RuntimeError) as caught,
            ):
                _run_custody(arranged)
            self.assertIsNone(caught.exception.__cause__)
            self.assertIsNone(caught.exception.__context__)
            custody = arranged.owner._run_cleanup_delegate  # noqa: SLF001
            self.assertEqual(arranged.owner._state, "run_retained")  # noqa: SLF001
            self.assertIsNotNone(custody)
            custody._generation_fence._require_active()  # noqa: SLF001
            arranged.owner._revoke_for_live_challenge_registry()  # noqa: SLF001
            self.assertEqual(arranged.owner._state, "revoked")  # noqa: SLF001

    def test_execution_source_ack_resumes_after_terminal_phase_before_alias_scrub(
        self,
    ) -> None:
        with _bound_memory() as arranged, _execution_transfer(arranged) as transfer:
            runtime, _, execution_destination, fence = transfer
            with (
                patch.object(type(runtime), "_clear", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                runtime._acknowledge_execution_custody_transfer(  # noqa: SLF001
                    destination=execution_destination
                )
            self.assertEqual(runtime._state, "transferred")  # noqa: SLF001
            self.assertIs(runtime._generation_fence, fence)  # noqa: SLF001
            self.assertIs(execution_destination._memory_generation_fence, fence)  # noqa: SLF001
            fence._require_active()  # noqa: SLF001
            runtime._acknowledge_execution_custody_transfer(  # noqa: SLF001
                destination=execution_destination
            )
            self.assertIsNone(runtime._generation_fence)  # noqa: SLF001

    def test_runtime_publication_recovers_every_source_retained_phase(self) -> None:
        with _bound_memory() as arranged:
            custody, session = _run_custody(arranged)
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            values = {
                "session": session,
                "vault": RecordingReadWriteVault(),
                "destination": destination,
            }
            with _interrupt_after(destination, "_deposit"), self.assertRaises(RuntimeError):
                custody._build_runtime_owners(**values)  # noqa: SLF001
            self.assertEqual(custody._state, "runtime_retained")  # noqa: SLF001
            with (
                _interrupt_after(custody, "_clear_transferred_fields"),
                self.assertRaises(RuntimeError),
            ):
                custody._build_runtime_owners(**values)  # noqa: SLF001
            with _interrupt_after(destination, "_publish"), self.assertRaises(RuntimeError):
                custody._build_runtime_owners(**values)  # noqa: SLF001
            self.assertEqual(
                (custody._state, destination._state),  # noqa: SLF001
                ("runtime_deposited", "published"),
            )
            attempt = (
                handoff_service._publish_sequential_response_construction_memory_runtime_attempt
            )

            def return_then_interrupt(*args: object, **inputs: object) -> bool:
                self.assertTrue(
                    attempt(*args, **inputs),
                    (custody._state, destination._state),  # noqa: SLF001
                )
                raise KeyboardInterrupt

            with (
                patch.object(
                    handoff_service,
                    "_publish_sequential_response_construction_memory_runtime_attempt",
                    side_effect=return_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody._build_runtime_owners(**values)  # noqa: SLF001
            custody._build_runtime_owners(**values)  # noqa: SLF001
            destination._claim()  # noqa: SLF001
            runtime = destination._claim()  # noqa: SLF001
            with (
                _interrupt_after(custody, "_acknowledge_memory_runtime_handoff"),
                self.assertRaises(KeyboardInterrupt),
            ):
                destination._acknowledge(runtime=runtime)  # noqa: SLF001
            destination._acknowledge(runtime=runtime)  # noqa: SLF001
            self.assertEqual(custody._state, "transferred")  # noqa: SLF001
            self.assertIsNone(custody._runtime_cleanup_delegate)  # noqa: SLF001
            runtime._revoke_before_execution_custody()  # noqa: SLF001
