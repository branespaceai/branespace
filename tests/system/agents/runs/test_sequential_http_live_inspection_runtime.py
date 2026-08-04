from __future__ import annotations

import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agent_runs.sequential.model_callback_facts as model_facts
from branespace.app.server.features.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.services.agent_runs.sequential.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _open_sequential_http_live_execution_slot,
)
from branespace.app.services.agent_runs.sequential.http_challenge_live_control import (
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agent_runs.sequential.http_live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agent_runs.sequential.http_live_inspection import (
    SQLiteSequentialHttpLiveInspector,
)
from branespace.app.services.agent_runs.sequential.http_production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
)
from branespace.app.services.agent_runs.sequential.sqlite_http_command_metadata import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.agent_runs.sequential.sqlite_inspection import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential_runtime import sequential_runtime_fixture

_MODEL_SENTINEL = "LIVE_MODEL_CONTENT_MUST_STAY_TRANSIENT"
_COMPUTER_SENTINEL = "LIVE_COMPUTER_CONTENT_MUST_STAY_TRANSIENT"


class SequentialHttpLiveInspectionRuntimeSystemTests(unittest.TestCase):
    def test_real_model_and_computer_t1_prefixes_are_live_then_fall_back_terminally(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            f"'arguments': ['%s', {_COMPUTER_SENTINEL!r}], 'cwd': '/tmp'}})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'done'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                command_origin="local.http",
                goal_text=_MODEL_SENTINEL,
                computer_allowance=1,
            ) as arranged,
        ):
            model_entered = threading.Event()
            release_model = threading.Event()
            computer_entered = threading.Event()
            release_computer = threading.Event()
            raw_control_slot = _open_sequential_http_live_execution_slot()
            http_slot = _SequentialHttpLiveControlSlot(_PublicationLane())
            self.addCleanup(http_slot.close_from_owner_thread)
            endpoint = _inspection_endpoint(arranged.app_home, http_slot)
            observations: dict[str, SequentialAgentRunInspection] = {}
            observer_failures: list[BaseException] = []
            exact_model_invoke = model_facts._invoke_typed_model_inference_provider
            exact_computer_invoke = ComputerResourceOperationHandoff.invoke

            def blocked_model_invoke(*args: object, **kwargs: object):
                model_entered.set()
                if not release_model.wait(timeout=10):
                    raise AssertionError("model T1 inspection barrier was not released")
                return exact_model_invoke(*args, **kwargs)

            def blocked_computer_invoke(
                handoff: ComputerResourceOperationHandoff,
                *args: object,
                **kwargs: object,
            ):
                computer_entered.set()
                if not release_computer.wait(timeout=10):
                    raise AssertionError("computer T1 inspection barrier was not released")
                return exact_computer_invoke(handoff, *args, **kwargs)

            def observe_live_prefixes() -> None:
                try:
                    raw_control = raw_control_slot.wait_for_control(timeout_seconds=2)
                    delegation = _required_delegation(
                        arranged.app_home,
                        raw_control.delegation_id,
                    )
                    identity = SequentialHttpConsumedRunIdentity(
                        challenge_id=delegation.scope.challenge_id,
                        invocation_id=delegation.scope.invocation_id,
                        job_id=raw_control.job_id,
                        run_id=raw_control.run_id,
                        delegation_id=raw_control.delegation_id,
                        memory_mode="disabled",
                    )
                    composite = _ProductionSequentialHttpLiveRunControl(
                        app_home=arranged.app_home,
                        verified_authority_scope=delegation.scope.payload["authority_scope"],
                        identity=identity,
                        control=raw_control,
                        presenter=None,
                        metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(
                            app_home=arranged.app_home
                        ),
                        settlement=_TerminalSettlement(),
                    )
                    http_slot.publish_from_owner(composite)

                    if not model_entered.wait(timeout=10):
                        raise AssertionError("model effect did not reach its T1 barrier")
                    observations["model_canonical"] = _canonical_inspection(
                        arranged.app_home,
                        raw_control.job_id,
                    )
                    observations["model_live"] = _required_live_inspection(
                        endpoint,
                        job_id=raw_control.job_id,
                    )
                    release_model.set()

                    if not computer_entered.wait(timeout=10):
                        raise AssertionError("computer effect did not reach its T1 barrier")
                    observations["computer_canonical"] = _canonical_inspection(
                        arranged.app_home,
                        raw_control.job_id,
                    )
                    observations["computer_live"] = _required_live_inspection(
                        endpoint,
                        job_id=raw_control.job_id,
                    )
                except BaseException as exc:
                    observer_failures.append(exc)
                finally:
                    release_model.set()
                    release_computer.set()

            observer = threading.Thread(
                target=observe_live_prefixes,
                name="sequential-http-live-inspection-observer",
            )
            observer.start()
            try:
                with (
                    patch.object(
                        model_facts,
                        "_invoke_typed_model_inference_provider",
                        new=blocked_model_invoke,
                    ),
                    patch.object(
                        ComputerResourceOperationHandoff,
                        "invoke",
                        new=blocked_computer_invoke,
                    ),
                ):
                    result = SequentialAgentRunCoordinator(
                        _live_control_slot=raw_control_slot
                    ).execute(arranged.custody)
            finally:
                release_model.set()
                release_computer.set()
                observer.join(timeout=10)

            self.assertFalse(observer.is_alive())
            self.assertEqual(observer_failures, [])
            self.assertEqual(result.state, "succeeded", repr(result))

            _assert_unknown_active_model(self, observations["model_canonical"])
            _assert_live_model(self, observations["model_live"])
            _assert_unknown_active_computer(self, observations["computer_canonical"])
            _assert_live_computer(self, observations["computer_live"])

            terminal_from_stale_slot = http_slot.inspect_current_run(
                inspector=endpoint._live_inspector,
                job_id=result.job_id,
                after_sequence=0,
                page_limit=32,
            )
            self.assertIsNotNone(terminal_from_stale_slot)
            assert terminal_from_stale_slot is not None
            self.assertEqual(terminal_from_stale_slot.classification, "completed")
            assert terminal_from_stale_slot.record is not None
            self.assertEqual(
                terminal_from_stale_slot.record["worker_custody_state"],
                "terminated_proven",
            )
            self.assertEqual(terminal_from_stale_slot.record["move_count"], 2)

            http_slot.close_from_owner_thread()
            terminal_after_fallback = _required_live_inspection(
                endpoint,
                job_id=result.job_id,
            )
            self.assertEqual(
                terminal_after_fallback.to_payload(),
                terminal_from_stale_slot.to_payload(),
            )

            serialized = json.dumps(
                to_json_compatible(
                    {
                        name: inspection.to_payload()
                        for name, inspection in {
                            **observations,
                            "terminal_from_stale_slot": terminal_from_stale_slot,
                            "terminal_after_fallback": terminal_after_fallback,
                        }.items()
                    }
                ),
                sort_keys=True,
            )
            self.assertNotIn(_MODEL_SENTINEL, serialized)
            self.assertNotIn(_COMPUTER_SENTINEL, serialized)


class _PublicationLane:
    def _live_control_published(self, control: object) -> None:
        self.control = control


class _SlotCustody:
    def __init__(self, slot: _SequentialHttpLiveControlSlot) -> None:
        self._slot = slot

    def inspect_live_sequential_run(self, **kwargs: object):
        return self._slot.inspect_current_run(**kwargs)


def _inspection_endpoint(
    app_home: Path,
    slot: _SequentialHttpLiveControlSlot,
) -> AppSequentialAgentRunsHttpEndpoint:
    endpoint = object.__new__(AppSequentialAgentRunsHttpEndpoint)
    endpoint._app_home = app_home
    endpoint._challenge_custody = _SlotCustody(slot)
    endpoint._live_inspector = SQLiteSequentialHttpLiveInspector(app_home=app_home)
    return endpoint


def _required_live_inspection(
    endpoint: AppSequentialAgentRunsHttpEndpoint,
    *,
    job_id: str,
) -> SequentialAgentRunInspection:
    result = endpoint._inspect_sync(
        job_id=job_id,
        after_sequence=0,
        page_limit=32,
    )
    inspection = result.sequential_inspection
    if inspection is None:
        raise AssertionError("sequential live inspection result is missing")
    return inspection


def _canonical_inspection(app_home: Path, job_id: str) -> SequentialAgentRunInspection:
    return SequentialAgentRunInspector(
        SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
    ).inspect(
        job_id=job_id,
        after_sequence=0,
        page_limit=32,
    )


def _required_delegation(app_home: Path, delegation_id: str):
    with closing(connect_existing_database(database_path(app_home))) as connection:
        delegation = SQLiteSequentialRunDelegationStore(connection).get(delegation_id)
    if delegation is None:
        raise AssertionError("sequential HTTP runtime delegation is missing")
    return delegation


def _assert_unknown_active_model(
    case: unittest.TestCase,
    inspection: SequentialAgentRunInspection,
) -> None:
    case.assertEqual(inspection.classification, "outcome_unknown")
    case.assertEqual(inspection.reason_code, "role_effect_outcome_unknown")
    assert inspection.record is not None
    case.assertEqual(inspection.record["worker_custody_state"], "unproven")
    case.assertEqual(inspection.record["move_count"], 1)


def _assert_live_model(
    case: unittest.TestCase,
    inspection: SequentialAgentRunInspection,
) -> None:
    case.assertEqual(inspection.classification, "running")
    case.assertEqual(inspection.reason_code, "run_in_progress")
    assert inspection.record is not None
    case.assertEqual(inspection.record["worker_custody_state"], "active_current")
    case.assertEqual(inspection.record["move_count"], 1)
    case.assertEqual(inspection.record["active_move_sequence"], 1)
    case.assertEqual(
        inspection.record["move_page"]["items"][0]["move_type"],
        "agent.run.model_inference.v1",
    )


def _assert_unknown_active_computer(
    case: unittest.TestCase,
    inspection: SequentialAgentRunInspection,
) -> None:
    case.assertEqual(inspection.classification, "outcome_unknown")
    case.assertEqual(inspection.reason_code, "computer_effect_outcome_unknown")
    assert inspection.record is not None
    case.assertEqual(inspection.record["worker_custody_state"], "unproven")
    case.assertEqual(inspection.record["move_count"], 2)
    case.assertTrue(inspection.record["resource_quarantined"])


def _assert_live_computer(
    case: unittest.TestCase,
    inspection: SequentialAgentRunInspection,
) -> None:
    case.assertEqual(inspection.classification, "running")
    case.assertEqual(inspection.reason_code, "run_in_progress")
    assert inspection.record is not None
    case.assertEqual(inspection.record["worker_custody_state"], "active_current")
    case.assertEqual(inspection.record["move_count"], 2)
    case.assertEqual(inspection.record["active_move_sequence"], 2)
    case.assertTrue(inspection.record["resource_quarantined"])
    items = inspection.record["move_page"]["items"]
    case.assertEqual(
        tuple((item["move_type"], item["state"]) for item in items),
        (
            ("agent.run.model_inference.v1", "completed"),
            ("agent.run.computer_execution.v1", "running"),
        ),
    )


if __name__ == "__main__":
    unittest.main()
