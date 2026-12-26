from __future__ import annotations

import copy
import os
import pickle
import tempfile
import threading
import unittest
from collections.abc import Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.publication import (
    retention as result_retention,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.publication import (
    retention_facade as result_retention_facade,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    fence as runtime_fence,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    result as local_production_result,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
)
from branespace.app.services.agents.runs.sequential.construction.production import (
    execution as production,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    LocalCliSequentialResponseConstructionProductionExecutionOwner,
    _claim_initialized_local_cli_sequential_response_construction_production_execution,
    _execute_local_cli_sequential_response_construction_production_owner,
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from tests.integration.agents.runs.response_construction.preparation import (
    test_initial_challenge as challenge_fixture,
)
from tests.integration.agents.runs.response_construction.sessions.test_initialization import (
    _approved,
)

_REQUEST_CANARY = "selected-v2-production-private-request-canary"
_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_SUCCESS_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': 'public-worker-output'}]}\n"
)
_FAILURE_SOURCE = (
    "def handle(request, context):\n    raise RuntimeError('expected selected-v2 worker failure')\n"
)


class SequentialResponseConstructionProductionResultTests(unittest.TestCase):
    def test_result_retention_pair_is_installed_only_into_exact_destination(self) -> None:
        self.assertFalse(hasattr(result_retention, "_DESTINATION_GUARD"))
        self.assertFalse(
            hasattr(
                result_retention,
                "_mint_local_cli_sequential_response_construction_result_retention_pair",
            )
        )
        destination = local_production_result._open_local_cli_response_construction_result_handoff()
        pair = destination._result_retention_pair
        self.assertIs(type(pair), tuple)
        self.assertIs(
            type(pair[0]),
            result_retention._LocalCliSequentialResponseConstructionResultRetentionPublisher,
        )
        self.assertIs(
            type(pair[1]),
            result_retention._LocalCliSequentialResponseConstructionResultRetentionVerifier,
        )
        self.assertIs(pair[0]._state, pair[1]._state)
        self.assertIs(pair[0]._state._result_destination, destination)
        self.assertIsNone(
            result_retention_facade._install_result_retention_pair_into_exact_destination(
                destination
            )
        )
        self.assertIs(destination._result_retention_pair, pair)
        with self.assertRaises(TypeError):
            result_retention_facade._install_result_retention_pair_into_exact_destination(object())
        with self.assertRaises(TypeError):
            result_retention._RuntimeFenceResultRetainedReceipt(
                _guard=object(),
                state=object(),
                retention_binding=object(),
                destination_binding=object(),
            )

    def test_runtime_fence_destination_bind_return_loss_reuses_exact_destination(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary), handler_source=_FAILURE_SOURCE) as arranged,
        ):
            owner = _open_local_cli_sequential_response_construction_production_execution_owner()
            fence = _open_local_cli_sequential_response_construction_runtime_fence()
            binding = fence._bind(
                mounted_runtime=arranged.mounted,
                process_gates=arranged.base.computer_process_gates,
            )
            bind_destination = (
                runtime_fence._bind_local_cli_sequential_response_construction_result_destination
            )
            captured: list[object] = []

            def bind_then_interrupt(*values: object, **named: object):
                destination_binding = bind_destination(*values, **named)
                captured.append(destination_binding)
                raise KeyboardInterrupt

            with (
                patch.object(
                    runtime_fence,
                    "_bind_local_cli_sequential_response_construction_result_destination",
                    side_effect=bind_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                owner._bind_local_cli_runtime_fence(binding=binding)
            destination = owner._result_destination
            self.assertIs(destination._runtime_bind_input, binding)
            self.assertIsNone(destination._runtime_fence_material)
            owner._bind_local_cli_runtime_fence(binding=binding)
            destination_binding = owner._runtime_fence_destination_binding()
            self.assertIs(destination_binding, captured[0])
            self.assertIs(destination._runtime_fence_material[0], binding)
            self.assertIs(destination._runtime_fence_material[1], destination_binding)
            bind_retained = type(destination)._bind_runtime_fence

            def retained_then_interrupt(result_destination, *, runtime_binding) -> None:
                bind_retained(
                    result_destination,
                    runtime_binding=runtime_binding,
                )
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(destination),
                    "_bind_runtime_fence",
                    new=retained_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                owner._bind_local_cli_runtime_fence(binding=binding)
            owner._bind_local_cli_runtime_fence(binding=binding)
            self.assertIs(owner._runtime_fence_destination_binding(), destination_binding)
            foreign = _open_local_cli_sequential_response_construction_production_execution_owner()
            with self.assertRaises(RuntimeError):
                foreign._bind_local_cli_runtime_fence(binding=binding)
            _claim_fenced_evidence_parts(owner=owner, arranged=arranged)
            self.assertTrue(arranged.base.runtime_scope.active)

    @unittest.skipUnless(hasattr(os, "fork"), "fork is required")
    def test_production_fence_facade_rejects_child_before_inherited_lock(self) -> None:
        owner = _open_local_cli_sequential_response_construction_production_execution_owner()
        lock_held = threading.Event()
        release_lock = threading.Event()

        def hold_lock() -> None:
            with owner._lock._lock:
                lock_held.set()
                release_lock.wait(5)

        thread = threading.Thread(target=hold_lock, daemon=True)
        thread.start()
        self.assertTrue(lock_held.wait(2))
        read_fd, write_fd = os.pipe()
        child = os.fork()
        if child == 0:
            os.close(read_fd)
            try:
                owner._runtime_fence_destination_binding()
            except RuntimeError:
                os.write(write_fd, b"rejected")
            except BaseException:
                os.write(write_fd, b"wrong")
            else:
                os.write(write_fd, b"accepted")
            os.close(write_fd)
            os._exit(0)
        os.close(write_fd)
        try:
            _, status = os.waitpid(child, 0)
            outcome = os.read(read_fd, 16)
        finally:
            os.close(read_fd)
            release_lock.set()
            thread.join(2)
        self.assertEqual(status, 0)
        self.assertEqual(outcome, b"rejected")

    def test_unresolved_cleanup_publishes_no_result_before_exact_fence(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_FAILURE_SOURCE,
            ) as arranged,
        ):
            initialized = _initialized(arranged)
            live_custody = initialized.live_custody
            self.assertIsNotNone(live_custody)
            identity = live_custody._claim_identity_facts()
            owner = _production_owner(initialized, arranged)
            with (
                patch.object(
                    local_production_result._LocalCliSequentialResponseConstructionProductionCleanupCustody,
                    "_attempt_before_runtime_fence",
                    side_effect=RuntimeError("injected unresolved cleanup"),
                ),
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )

            self.assertEqual(owner._terminal_publication_state(), "cleanup_required")
            with self.assertRaises(RuntimeError):
                owner._claim_terminal_result()
            destination = owner._result_destination
            self.assertIsNone(destination._result)
            cleanup = destination._cleanup
            self.assertIsNotNone(cleanup)
            correlation = destination._cleanup_projection
            self.assertIsNotNone(correlation)
            self.assertIs(
                correlation.state,
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            )
            self.assertTrue(correlation.lifecycle_present)
            self.assertEqual(correlation.challenge_id, identity.challenge_id)
            self.assertEqual(correlation.invocation_id, identity.invocation_id)
            self.assertEqual(correlation.job_id, identity.job_id)
            self.assertEqual(correlation.run_id, identity.run_id)
            self.assertEqual(correlation.delegation_id, identity.delegation_id)
            self.assertIsNone(correlation.disclosure)
            cleanup._attempt_before_runtime_fence()
            self.assertIsNone(cleanup._live)
            self.assertIsNone(cleanup._production)
            self.assertIsNone(cleanup._foreground)
            self.assertIsNone(cleanup._launch)
            self.assertEqual(owner._terminal_publication_state(), "cleanup_required")
            self.assertIsNone(destination._result)
            with self.assertRaises(TypeError):
                owner._settle_cleanup_after_local_cli_runtime_fence(evidence=object())
            evidence = _claim_fenced_evidence(owner=owner, arranged=arranged)
            owner._settle_cleanup_after_local_cli_runtime_fence(evidence=evidence)
            self.assertEqual(owner._terminal_publication_state(), "result_ready")
            result = owner._claim_terminal_result()
            self.assertEqual(result.state, "projected")
            self.assertIs(
                result.command_result.state,
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            )
            self.assertTrue(result.command_result.lifecycle_present)
            self.assertFalse(result.command_result.resource_quarantined)
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_cleanup_construction_interruption_recovers_from_preopened_result_root(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_FAILURE_SOURCE,
            ) as arranged,
        ):
            initialized = _initialized(arranged)
            live = initialized.live_custody
            self.assertIsNotNone(live)
            owner = _production_owner(initialized, arranged)
            with (
                patch.object(
                    type(live),
                    "_claim_for_worker_launch",
                    side_effect=KeyboardInterrupt,
                ),
                patch.object(
                    production,
                    "_open_local_cli_response_construction_cleanup",
                    side_effect=KeyboardInterrupt,
                ),
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
                self.assertRaises(KeyboardInterrupt),
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )

            destination = owner._result_destination
            self.assertEqual(owner._terminal_publication_state(), "cleanup_required")
            self.assertIsNone(destination._cleanup)
            self.assertIsNone(destination._result)
            cleanup = destination._ensure_cleanup_custody(source=owner)
            self.assertIs(cleanup, destination._ensure_cleanup_custody(source=owner))
            cleanup._attempt_before_runtime_fence()
            self.assertIsNone(cleanup._live)
            self.assertIsNone(cleanup._production)
            self.assertIsNone(cleanup._foreground)
            self.assertIsNone(cleanup._launch)
            self.assertEqual(owner._terminal_publication_state(), "cleanup_required")
            self.assertIsNone(destination._result)
            evidence = _claim_fenced_evidence(owner=owner, arranged=arranged)
            self.assertIs(destination._source, owner)
            self.assertEqual(destination._state, "cleanup_pending")
            with patch.object(
                type(cleanup),
                "_resource_quarantined_evidence",
                return_value=True,
            ):
                owner._settle_cleanup_after_local_cli_runtime_fence(evidence=evidence)
            result = owner._claim_terminal_result()
            self.assertEqual(result.state, "projected")
            self.assertIs(
                result.command_result.state,
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            )
            self.assertFalse(result.command_result.lifecycle_present)
            self.assertFalse(result.command_result.resource_quarantined)
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_terminal_result_publication_survives_caller_continuation_interruption(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_FAILURE_SOURCE,
            ) as arranged,
        ):
            owner = _production_owner(_initialized(arranged), arranged)
            with self.assertRaises(RuntimeError):
                owner._claim_runtime_fence_result_retained_receipt()
            publish = production._publish_terminal_result
            publisher_type = (
                result_retention._LocalCliSequentialResponseConstructionResultRetentionPublisher
            )
            publish_retained = publisher_type._publish_result_retained
            calls = 0
            retained_states: list[tuple[str, object]] = []

            def publish_then_interrupt(*values: object) -> None:
                nonlocal calls
                calls += 1
                publish(*values)
                raise KeyboardInterrupt

            def retain_exact_result(destination_publisher, *, destination_binding) -> None:
                destination = owner._result_destination
                retained_states.append(
                    (
                        local_production_result._terminal_result_phase(destination),
                        destination._result,
                    )
                )
                publish_retained(
                    destination_publisher,
                    destination_binding=destination_binding,
                )

            with (
                patch.object(
                    production,
                    "_publish_terminal_result",
                    side_effect=publish_then_interrupt,
                ),
                patch.object(
                    publisher_type,
                    "_publish_result_retained",
                    new=retain_exact_result,
                ),
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
                self.assertRaises(KeyboardInterrupt),
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )

            self.assertEqual(calls, 1)
            self.assertEqual(owner._terminal_publication_state(), "result_ready")
            result = owner._claim_terminal_result()
            receipt = owner._claim_runtime_fence_result_retained_receipt()
            with self.assertRaises(RuntimeError):
                owner._acknowledge_terminal_result(result)
            self.assertIs(type(receipt), result_retention._RuntimeFenceResultRetainedReceipt)
            self.assertEqual(retained_states, [("published", result)])
            self.assertEqual(result.state, "projected")
            self.assertIs(
                result.command_result.state,
                AgentRunSequentialResponseConstructionCommandResultState.FAILED,
            )
            self.assertIsNone(result.command_result.disclosure)
            for operation in (
                lambda: copy.copy(receipt),
                lambda: copy.deepcopy(receipt),
                lambda: pickle.dumps(receipt),
            ):
                with self.assertRaises(TypeError):
                    operation()
            destination_binding, binding, fence, evidence = _claim_fenced_evidence_parts(
                owner=owner,
                arranged=arranged,
            )
            verifier = destination_binding._retention_verifier
            claim_retained = type(verifier)._claim_result_retained
            acknowledge_retained = type(verifier)._acknowledge_result_retained
            scrub_fence = type(fence)._scrub_acknowledged
            interruptions = {"claim": 0, "ack": 0, "scrub": 0}

            def claim_then_interrupt(endpoint, **values: object) -> None:
                claim_retained(endpoint, **values)
                interruptions["claim"] += 1
                if interruptions["claim"] == 1:
                    raise KeyboardInterrupt

            def acknowledge_then_interrupt(endpoint, **values: object) -> None:
                acknowledge_retained(endpoint, **values)
                interruptions["ack"] += 1
                if interruptions["ack"] == 1:
                    raise KeyboardInterrupt

            def scrub_then_interrupt(fence_owner) -> None:
                scrub_fence(fence_owner)
                interruptions["scrub"] += 1
                if interruptions["scrub"] == 1:
                    raise KeyboardInterrupt

            with (
                patch.object(
                    type(verifier),
                    "_claim_result_retained",
                    new=claim_then_interrupt,
                ),
                patch.object(
                    type(verifier),
                    "_acknowledge_result_retained",
                    new=acknowledge_then_interrupt,
                ),
                patch.object(
                    type(fence),
                    "_scrub_acknowledged",
                    new=scrub_then_interrupt,
                ),
            ):
                for _phase in range(3):
                    with self.assertRaises(KeyboardInterrupt):
                        fence._acknowledge_fenced_evidence(
                            binding=binding,
                            destination_binding=destination_binding,
                            evidence=evidence,
                            result_retained_receipt=receipt,
                        )
                fence._acknowledge_fenced_evidence(
                    binding=binding,
                    destination_binding=destination_binding,
                    evidence=evidence,
                    result_retained_receipt=receipt,
                )
            self.assertEqual(interruptions, {"claim": 2, "ack": 2, "scrub": 2})
            self.assertEqual(verifier._state._state, "acknowledged")
            self.assertIs(owner._result_destination._result, result)
            self.assertIsNone(fence._result_destination)
            owner._acknowledge_terminal_result(result)
            self.assertEqual(result.state, "acknowledged")
            self.assertIsNone(result.command_result)
            self.assertIsNone(result.operation)
            self.assertFalse(
                _reaches_private_material(
                    owner,
                    prepare_result=arranged.prepare_result,
                )
            )

    def test_foreign_exact_result_receipt_cannot_ack_another_runtime_fence(self) -> None:
        with (
            tempfile.TemporaryDirectory() as first_temporary,
            tempfile.TemporaryDirectory() as second_temporary,
        ):
            retained: list[tuple[object, object, tuple[object, ...]]] = []
            for temporary in (first_temporary, second_temporary):
                with _arranged(
                    Path(temporary),
                    handler_source=_FAILURE_SOURCE,
                ) as arranged:
                    owner = _production_owner(_initialized(arranged), arranged)
                    with closing(
                        connect_existing_database(database_path(arranged.base.app_home))
                    ) as connection:
                        _execute_local_cli_sequential_response_construction_production_owner(
                            owner=owner,
                            foreground=_open_sequential_agent_foreground_execution_owner(),
                            computer_process_gates=arranged.base.computer_process_gates,
                            event_reader=SQLiteEventStore(connection),
                        )
                    result = owner._claim_terminal_result()
                    receipt = owner._claim_runtime_fence_result_retained_receipt()
                    fence_parts = _claim_fenced_evidence_parts(
                        owner=owner,
                        arranged=arranged,
                    )
                    retained.append((owner, result, (receipt, *fence_parts)))

            first_owner, first_result, first_material = retained[0]
            second_owner, second_result, second_material = retained[1]
            first_receipt, first_destination, first_binding, first_fence, first_evidence = (
                first_material
            )
            second_receipt, second_destination, second_binding, second_fence, second_evidence = (
                second_material
            )
            self.assertIs(type(first_receipt), type(second_receipt))
            self.assertIsNot(first_receipt, second_receipt)
            with self.assertRaises(RuntimeError):
                first_fence._acknowledge_fenced_evidence(
                    binding=first_binding,
                    destination_binding=first_destination,
                    evidence=first_evidence,
                    result_retained_receipt=second_receipt,
                )
            first_fence._acknowledge_fenced_evidence(
                binding=first_binding,
                destination_binding=first_destination,
                evidence=first_evidence,
                result_retained_receipt=first_receipt,
            )
            first_owner._acknowledge_terminal_result(first_result)
            second_fence._acknowledge_fenced_evidence(
                binding=second_binding,
                destination_binding=second_destination,
                evidence=second_evidence,
                result_retained_receipt=second_receipt,
            )
            second_owner._acknowledge_terminal_result(second_result)


@contextmanager
def _arranged(root: Path, *, handler_source: str):
    original_runtime_fixture = challenge_fixture.sequential_runtime_fixture

    def configured_runtime_fixture(runtime_root: Path, **values: object):
        return original_runtime_fixture(
            runtime_root,
            goal_text=_REQUEST_CANARY,
            **values,
        )

    with (
        patch.object(challenge_fixture, "_SOURCE", handler_source),
        patch.object(
            challenge_fixture,
            "sequential_runtime_fixture",
            side_effect=configured_runtime_fixture,
        ),
        challenge_fixture._arranged(root) as arranged,
    ):
        yield arranged


class _InitializedFixture:
    __slots__ = ("handoff", "live_custody", "status")

    def __init__(self, *, status, handoff, live_custody) -> None:
        self.status = status
        self.handoff = handoff
        self.live_custody = live_custody


def _initialized(arranged):
    approved = _approved(arranged)
    handoff = SequentialResponseConstructionSessionInitializationHandoff()
    with patch.object(
        SQLiteConversationSession,
        "transaction_utc_timestamp",
        return_value=arranged.postapproval_at,
    ):
        initialized = _initialize_approved_sequential_response_construction_agent_session(
            approved=approved,
            handoff=handoff,
        )
    if initialized.state != "initialized":
        raise AssertionError("selected-v2 session did not initialize")
    live = handoff.claim_initialized()
    return _InitializedFixture(
        status=initialized,
        handoff=handoff,
        live_custody=live,
    )


def _production_owner(
    initialized: _InitializedFixture,
    arranged,
) -> LocalCliSequentialResponseConstructionProductionExecutionOwner:
    owner = _open_local_cli_sequential_response_construction_production_execution_owner()
    fence = _open_local_cli_sequential_response_construction_runtime_fence()
    binding = fence._bind(
        mounted_runtime=arranged.mounted,
        process_gates=arranged.base.computer_process_gates,
    )
    owner._bind_local_cli_runtime_fence(binding=binding)
    _claim_initialized_local_cli_sequential_response_construction_production_execution(
        initialized.status,
        handoff=initialized.handoff,
        destination=owner,
    )
    return owner


def _acknowledge_fenced_result(*, owner, result, arranged) -> None:
    receipt = owner._claim_runtime_fence_result_retained_receipt()
    destination_binding, binding, fence, evidence = _claim_fenced_evidence_parts(
        owner=owner,
        arranged=arranged,
    )
    fence._acknowledge_fenced_evidence(
        binding=binding,
        destination_binding=destination_binding,
        evidence=evidence,
        result_retained_receipt=receipt,
    )
    owner._acknowledge_terminal_result(result)


def _claim_fenced_evidence(*, owner, arranged):
    return _claim_fenced_evidence_parts(owner=owner, arranged=arranged)[3]


def _claim_fenced_evidence_parts(*, owner, arranged):
    destination_binding = owner._runtime_fence_destination_binding()
    binding = destination_binding._binding
    fence = destination_binding._owner
    arranged.runtime_scope.revoke()
    if not fence._settle(
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=arranged.mounted,
        runtime_scope=binding._runtime_scope,
        process_gates=arranged.base.computer_process_gates,
    ):
        raise AssertionError("selected-v2 runtime fence did not settle")
    evidence = fence._claim_fenced_evidence(
        binding=binding,
        destination_binding=destination_binding,
    )
    return destination_binding, binding, fence, evidence


def _reaches_private_material(
    value: object,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    depth: int = 0,
    seen: set[int] | None = None,
) -> bool:
    if value is prepare_result or type(value) is SequentialRunResponseConstructionPrepareResult:
        return True
    if _contains_private_text(value):
        return True
    if depth > 14 or value is None or isinstance(value, int | float | bool):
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
    return any(
        _reaches_private_material(
            child,
            prepare_result=prepare_result,
            depth=depth + 1,
            seen=visited,
        )
        for child in children
    )


def _contains_private_text(value: object) -> bool:
    if isinstance(value, str):
        return _REQUEST_CANARY in value or _TOKEN in value
    if isinstance(value, bytes):
        return _REQUEST_CANARY.encode() in value or _TOKEN.encode() in value
    return False


if __name__ == "__main__":
    unittest.main()
