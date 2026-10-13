from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from inspect import getsource
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.memory import (
    runtime_handoff as handoff_service,
)
from branespace.app.services.agents.runs.sequential.construction.memory.runtime_handoff import (
    _open_sequential_response_construction_memory_runtime_handoff,
)
from branespace.app.services.agents.runs.sequential.construction.preparation import (
    cleanup as prepared_cleanup_service,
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
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    acquire_memory_active_generation_shared_scope_fence,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.integration.agents.runs.response_construction.preparation.test_memory_owner import (
    _arranged_bound,
    _run_custody,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class SequentialResponseConstructionMemoryRuntimeHandoffTests(unittest.TestCase):
    def test_outer_source_transfer_ack_is_resumable_and_never_releases_fence(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary), acknowledge_source=False) as arranged,
        ):
            admission = arranged.admission.initial_challenge_prebinding
            outer = admission._outer_prebinding  # noqa: SLF001
            fence, receipt = arranged.owner._source_generation_fence_for_preparation_ack()  # noqa: E501, SLF001
            acknowledge = type(outer)._acknowledge_response_construction_generation_fence_transfer  # noqa: E501, SLF001

            def acknowledge_then_interrupt(source: object, **values: object) -> None:
                acknowledge(source, **values)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(outer),
                    "_acknowledge_response_construction_generation_fence_transfer",
                    new=acknowledge_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                admission._acknowledge_response_construction_initial_owner_transfer(  # noqa: SLF001
                    fence=fence,
                    receipt=receipt,
                )
            self.assertEqual(admission._response_construction_source_state, "transfer_pending")  # noqa: E501, SLF001
            admission._acknowledge_response_construction_initial_owner_transfer(  # noqa: SLF001
                fence=fence,
                receipt=receipt,
            )
            self.assertEqual(admission._response_construction_source_state, "transferred")  # noqa: E501, SLF001
            self.assertIsNone(admission._response_construction_fence)  # noqa: SLF001
            fence._require_active()  # noqa: SLF001
            outer._revalidate_currentness()  # noqa: SLF001

    def test_outer_cleanup_excludes_late_transfer_and_retries_exact_fence(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary), acknowledge_source=False) as arranged,
        ):
            admission = arranged.admission.initial_challenge_prebinding
            outer = admission._outer_prebinding  # noqa: SLF001
            fence, receipt = arranged.owner._source_generation_fence_for_preparation_ack()  # noqa: E501, SLF001
            release = type(fence)._release_for_sequential_response_construction_cleanup  # noqa: E501, SLF001
            attempts = 0

            def fail_once(owner: object) -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise RuntimeError("fence")
                release(owner)

            with patch.object(
                type(fence),
                "_release_for_sequential_response_construction_cleanup",
                new=fail_once,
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

    def test_post_builder_failure_retains_exact_runtime_cleanup_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            with (
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
                patch.object(
                    type(custody),
                    "_clear_transferred_fields",
                    side_effect=KeyboardInterrupt,
                ),
                self.assertRaises(RuntimeError),
            ):
                custody._build_runtime_owners(  # noqa: SLF001
                    session=session,
                    event_reader=SQLiteEventStore(connection),
                    vault=RecordingReadWriteVault(),
                    destination=destination,
                )
            self.assertEqual(custody._state, "runtime_retained")  # noqa: SLF001
            self.assertIsNotNone(custody._runtime_cleanup_delegate)  # noqa: SLF001
            custody.revoke_before_runtime_transfer()
            self.assertEqual(custody._state, "revoked")  # noqa: SLF001
            self.assertIsNone(custody._runtime_cleanup_delegate)  # noqa: SLF001

    def test_initial_source_retains_run_destination_across_completion_interrupt(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            clear = type(arranged.owner)._clear_sensitive_fields  # noqa: SLF001

            def clear_then_interrupt(owner: object) -> None:
                clear(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(arranged.owner),
                    "_clear_sensitive_fields",
                    new=clear_then_interrupt,
                ),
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

    def test_runtime_cleanup_retries_recall_observe_and_fence_independently(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                custody._build_runtime_owners(  # noqa: SLF001
                    session=session,
                    event_reader=SQLiteEventStore(connection),
                    vault=RecordingReadWriteVault(),
                    destination=destination,
                )
            runtime = destination._claim()  # noqa: SLF001
            destination._acknowledge(runtime=runtime)  # noqa: SLF001
            recall = runtime._recall_owner  # noqa: SLF001
            observe = runtime._observe_owner  # noqa: SLF001
            fence = runtime._generation_fence  # noqa: SLF001
            recall_revoke = type(recall)._revoke_for_sequential_response_construction_cleanup  # noqa: E501, SLF001
            observe_revoke = type(observe)._revoke_for_sequential_response_construction_cleanup  # noqa: E501, SLF001
            fence_release = type(fence)._release_for_sequential_response_construction_cleanup  # noqa: E501, SLF001
            attempts = {"recall": 0, "observe": 0, "fence": 0}

            def fail_recall_once(owner: object, **values: object) -> None:
                attempts["recall"] += 1
                if attempts["recall"] == 1:
                    raise RuntimeError("recall")
                recall_revoke(owner, **values)

            def fail_observe_once(owner: object, **values: object) -> None:
                attempts["observe"] += 1
                if attempts["observe"] == 1:
                    raise RuntimeError("observe")
                observe_revoke(owner, **values)

            def fail_fence_once(owner: object) -> None:
                attempts["fence"] += 1
                if attempts["fence"] == 1:
                    raise RuntimeError("fence")
                fence_release(owner)

            with (
                patch.object(
                    type(recall),
                    "_revoke_for_sequential_response_construction_cleanup",
                    new=fail_recall_once,
                ),
                patch.object(
                    type(observe),
                    "_revoke_for_sequential_response_construction_cleanup",
                    new=fail_observe_once,
                ),
                patch.object(
                    type(fence),
                    "_release_for_sequential_response_construction_cleanup",
                    new=fail_fence_once,
                ),
            ):
                with self.assertRaises(RuntimeError):
                    runtime._revoke_before_execution_custody()  # noqa: SLF001
                self.assertEqual(runtime._state, "cleanup_pending")  # noqa: SLF001
                self.assertIs(runtime._recall_owner, recall)  # noqa: SLF001
                self.assertIs(runtime._observe_owner, observe)  # noqa: SLF001
                self.assertIs(runtime._generation_fence, fence)  # noqa: SLF001
                runtime._revoke_before_execution_custody()  # noqa: SLF001
            self.assertEqual(runtime._state, "revoked")  # noqa: SLF001
            self.assertIsNone(runtime._generation_fence)  # noqa: SLF001

    def test_runtime_source_ack_resumes_after_terminal_phase_before_alias_scrub(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                custody._build_runtime_owners(  # noqa: SLF001
                    session=session,
                    event_reader=SQLiteEventStore(connection),
                    vault=RecordingReadWriteVault(),
                    destination=destination,
                )
            runtime = destination._claim()  # noqa: SLF001
            clear = type(custody)._clear_transferred_fields  # noqa: SLF001

            def clear_then_interrupt(owner: object) -> None:
                clear(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(custody),
                    "_clear_transferred_fields",
                    new=clear_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                destination._acknowledge(runtime=runtime)  # noqa: SLF001
            self.assertEqual(custody._state, "transferred")  # noqa: SLF001
            self.assertIs(custody._runtime_cleanup_delegate, runtime)  # noqa: SLF001
            destination._acknowledge(runtime=runtime)  # noqa: SLF001
            self.assertIsNone(custody._runtime_cleanup_delegate)  # noqa: SLF001
            runtime._revoke_before_execution_custody()  # noqa: SLF001

    def test_execution_source_ack_resumes_after_terminal_phase_before_alias_scrub(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            runtime_destination = _open_sequential_response_construction_memory_runtime_handoff()
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                custody._build_runtime_owners(  # noqa: SLF001
                    session=session,
                    event_reader=SQLiteEventStore(connection),
                    vault=RecordingReadWriteVault(),
                    destination=runtime_destination,
                )
            runtime = runtime_destination._claim()  # noqa: SLF001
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

    def test_foreground_claim_releases_exact_memory_fence_and_resumes_return_loss(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            runtime_destination = _open_sequential_response_construction_memory_runtime_handoff()
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                custody._build_runtime_owners(  # noqa: SLF001
                    session=session,
                    event_reader=SQLiteEventStore(connection),
                    vault=RecordingReadWriteVault(),
                    destination=runtime_destination,
                )
            runtime = runtime_destination._claim()  # noqa: SLF001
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
            runtime._acknowledge_execution_custody_transfer(  # noqa: SLF001
                destination=execution_destination
            )
            foreign_fence = acquire_memory_active_generation_shared_scope_fence(
                app_home=arranged.base.app_home,
                provider_plugin_id="plugin.memory.foreign",
                memory_scope_id="memory.scope.foreign",
            )
            release = type(fence)._release_for_sequential_response_construction_cleanup  # noqa: E501, SLF001
            release_calls = 0

            def release_then_interrupt(owner: object) -> None:
                nonlocal release_calls
                release_calls += 1
                release(owner)
                if release_calls == 1:
                    raise KeyboardInterrupt

            try:
                with (
                    patch.object(
                        type(fence),
                        "_release_for_sequential_response_construction_cleanup",
                        new=release_then_interrupt,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    execution_destination._claim_for_foreground_run()  # noqa: SLF001
                self.assertEqual(execution_destination._state, "ready")  # noqa: SLF001
                self.assertIs(  # noqa: SLF001
                    execution_destination._memory_generation_fence,
                    fence,
                )
                retained_release = execution_destination._memory_generation_fence_release  # noqa: E501, SLF001
                self.assertIs(retained_release[0], fence)
                self.assertEqual(retained_release[2], "retained")

                execution_destination._memory_generation_fence = foreign_fence  # noqa: SLF001
                with self.assertRaises(RuntimeError):
                    execution_destination._claim_for_foreground_run()  # noqa: SLF001
                self.assertEqual(release_calls, 1)
                execution_destination._memory_generation_fence = None  # noqa: SLF001
                with self.assertRaises(RuntimeError):
                    execution_destination._claim_for_foreground_run()  # noqa: SLF001
                self.assertEqual(release_calls, 1)
                execution_destination._memory_generation_fence = fence  # noqa: SLF001

                with (
                    patch.object(
                        type(fence),
                        "_release_for_sequential_response_construction_cleanup",
                        new=release_then_interrupt,
                    ),
                    patch.object(
                        prepared_cleanup_service,
                        "_peek_unclaimed_prepared",
                        side_effect=AssertionError("preparation reran"),
                    ),
                ):
                    claimed = execution_destination._claim_for_foreground_run()  # noqa: SLF001
                self.assertIs(claimed, execution_custody)
                self.assertEqual(release_calls, 2)
                self.assertEqual(execution_destination._state, "running")  # noqa: SLF001
                self.assertIsNone(  # noqa: SLF001
                    execution_destination._memory_generation_fence
                )
                self.assertIsNone(  # noqa: SLF001
                    execution_destination._memory_generation_fence_release
                )
            finally:
                foreign_fence._release_for_sequential_response_construction_cleanup()  # noqa: SLF001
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

    def test_runtime_publication_recovers_every_source_retained_phase(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            custody, session = _run_custody(arranged)
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                values = {
                    "session": session,
                    "event_reader": SQLiteEventStore(connection),
                    "vault": RecordingReadWriteVault(),
                    "destination": destination,
                }
                deposit = type(destination)._deposit  # noqa: SLF001

                def deposit_then_interrupt(owner: object, **inputs: object) -> None:
                    deposit(owner, **inputs)
                    raise KeyboardInterrupt

                with (
                    patch.object(
                        type(destination),
                        "_deposit",
                        new=deposit_then_interrupt,
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    custody._build_runtime_owners(**values)  # noqa: SLF001
                self.assertEqual(custody._state, "runtime_retained")  # noqa: SLF001
                clear = type(custody)._clear_transferred_fields  # noqa: SLF001

                def clear_then_interrupt(owner: object) -> None:
                    clear(owner)
                    raise KeyboardInterrupt

                with (
                    patch.object(
                        type(custody),
                        "_clear_transferred_fields",
                        new=clear_then_interrupt,
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    custody._build_runtime_owners(**values)  # noqa: SLF001
                publish = type(destination)._publish  # noqa: SLF001

                def publish_then_interrupt(owner: object, **inputs: object) -> None:
                    publish(owner, **inputs)
                    raise KeyboardInterrupt

                with (
                    patch.object(
                        type(destination),
                        "_publish",
                        new=publish_then_interrupt,
                    ),
                    self.assertRaises(RuntimeError),
                ):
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
            acknowledge = type(custody)._acknowledge_memory_runtime_handoff  # noqa: SLF001

            def acknowledge_then_interrupt(owner: object, **inputs: object) -> None:
                acknowledge(owner, **inputs)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(custody),
                    "_acknowledge_memory_runtime_handoff",
                    new=acknowledge_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                destination._acknowledge(runtime=runtime)  # noqa: SLF001
            destination._acknowledge(runtime=runtime)  # noqa: SLF001
            self.assertEqual(custody._state, "transferred")  # noqa: SLF001
            self.assertIsNone(custody._runtime_cleanup_delegate)  # noqa: SLF001
            runtime._revoke_before_execution_custody()  # noqa: SLF001
