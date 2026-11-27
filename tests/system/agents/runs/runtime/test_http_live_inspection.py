from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from httpx import Response

import branespace.app.services.agents.runs.sequential.callbacks.model.facts as model_facts
from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerBootstrapSession
from branespace.app.server.application import main as server_main
from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_http_live_execution_slot,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
    SequentialHttpLiveInspector,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    cli_approval as cli_approval,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval import (
    approve_sequential_run_challenge_from_local_controlling_terminal,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
    list_shared_quarantining_physical_resource_lock_ids,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.release_resilience import http_contention as c
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    sequential_runtime_fixture,
)
from tests.support.agents.storage_inspection.commands import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)
from tests.support.computer.resources.mounts import _patched_host_facts
from tests.support.models import provider_options as model_fixtures
from tests.support.substrate.home import sqlite_storage_provider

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


class SequentialHttpPhysicalResourceContentionSystemTests(unittest.TestCase):
    def test_http_worker_and_actual_model_handler_hold_no_native_storage_lease(self):
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    result = context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': block['type'], 'text': block['text']} for block in result['output']]}\n"
        )
        original_source = model_fixtures._provider_runtime_source

        def model_source(**kwargs):
            original = original_source(**kwargs)
            rejected = (
                'raise AssertionError("provider handler must not run during options inspection")'
            )
            self.assertEqual(original.count(rejected), 1)
            return original.replace(
                rejected,
                "return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'done'}]}",
            )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            with (
                patch.object(c, "_agent_source", return_value=source),
                patch.object(model_fixtures, "_provider_runtime_source", side_effect=model_source),
            ):
                arranged = c.arrange_fixture(root, paths=c.ContentionPaths(root))
            with (
                _patched_host_facts(),
                patch.object(
                    server_main,
                    "_generate_http_command_authority_secret",
                    return_value=c.AUTHORITY_TOKEN,
                ),
            ):
                app = server_main.create_server_app(
                    app_home=arranged.app_home, plugin_source_roots=(arranged.plugin_source_root,)
                )
                with TestClient(app) as client:
                    resources = self._resource_references(client)
                    packet = self._prepare_and_approve(
                        client,
                        home=arranged.app_home,
                        resource_reference=resources[c.ALIAS_A_LABEL],
                        goal="lease-free model",
                    )
                    owners, readings, observer_errors = set(), [], []
                    runtime = app.state.plugin_runtime.loading_result
                    handler = next(
                        item.handler
                        for item in runtime.provider_handlers
                        if item.provider_id == model_fixtures.PROVIDER_ID
                    )
                    while hasattr(handler, "__wrapped__"):
                        handler = handler.__wrapped__
                    lease = ConnectionOwner.lease
                    execute = AgentRunSequentialWorkerBootstrapSession.execute

                    @contextmanager
                    def observe_lease(owner, *args, **kwargs):
                        owners.add(owner)
                        with lease(owner, *args, **kwargs) as borrowed:
                            yield borrowed

                    def observe(label):
                        try:
                            readings.append(
                                (label, sum(owner.state().active for owner in tuple(owners)))
                            )
                        except Exception as error:
                            observer_errors.append(type(error).__name__)

                    def observed_execute(worker, **kwargs):
                        observe("worker.execute")
                        return execute(worker, **kwargs)

                    def profile(frame, event, _argument):
                        if event == "call" and frame.f_code is handler.__code__:
                            observe("model.infer")

                    self.assertIsNone(sys.getprofile())
                    self.assertIsNone(threading.getprofile())
                    with (
                        patch.object(ConnectionOwner, "lease", observe_lease),
                        patch.object(
                            AgentRunSequentialWorkerBootstrapSession, "execute", observed_execute
                        ),
                    ):
                        try:
                            threading.setprofile_all_threads(profile)
                            response = c.start_run(
                                client, packet=packet, idempotency_key="lease-free-http"
                            )
                        finally:
                            threading.setprofile_all_threads(None)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["state"], "succeeded", response.text)
                    self.assertTrue(owners)
                    self.assertEqual(observer_errors, [])
                    self.assertEqual(readings, [("worker.execute", 0), ("model.infer", 0)])

    def test_two_alias_runs_contend_at_t1_through_authenticated_http(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            paths = c.ContentionPaths(root)
            arranged = c.arrange_fixture(root, paths=paths)

            with (
                _patched_host_facts(),
                patch.object(
                    server_main,
                    "_generate_http_command_authority_secret",
                    return_value=c.AUTHORITY_TOKEN,
                ),
            ):
                app = server_main.create_server_app(
                    app_home=arranged.app_home,
                    plugin_source_roots=(arranged.plugin_source_root,),
                )
                with TestClient(app) as client:
                    self._run_contention_proof(
                        client,
                        arranged=arranged,
                        paths=paths,
                    )

    def _run_contention_proof(
        self,
        client: TestClient,
        *,
        arranged: model_fixtures._OptionsFixture,
        paths: c.ContentionPaths,
    ) -> None:
        resources = self._resource_references(client)
        first_packet = self._prepare_and_approve(
            client,
            home=arranged.app_home,
            resource_reference=resources[c.ALIAS_A_LABEL],
            goal=c.FIRST_GOAL,
        )

        pool = ThreadPoolExecutor(max_workers=2)
        first_future: Future[Response] | None = None
        second_future: Future[Response] | None = None
        try:
            first_future = pool.submit(
                c.start_run,
                client,
                packet=first_packet,
                idempotency_key=c.FIRST_KEY,
            )
            c.wait_for_path(paths.first_agent_entered, future=first_future)
            first = c.consumed_identity(
                arranged.app_home,
                challenge_id=first_packet["challenge_id"],
            )

            second_packet = self._prepare_and_approve(
                client,
                home=arranged.app_home,
                resource_reference=resources[c.ALIAS_B_LABEL],
                goal=c.SECOND_GOAL,
            )
            second_future = pool.submit(
                c.start_run,
                client,
                packet=second_packet,
                idempotency_key=c.SECOND_KEY,
            )
            c.wait_for_path(paths.second_agent_entered, future=second_future)
            second = c.consumed_identity(
                arranged.app_home,
                challenge_id=second_packet["challenge_id"],
            )
            self._assert_two_consumed_runs_before_t1(
                arranged.app_home,
                first=first,
                second=second,
            )

            c.release(paths.first_agent_release)
            c.wait_for_path(paths.alias_a_dispatch_log, future=first_future)
            ownership = self._assert_first_t1_and_second_pre_t1(
                arranged.app_home,
                first=first,
                second=second,
            )

            c.release(paths.second_agent_release)
            second_body = c.exact_start_result(
                self,
                second_future.result(timeout=c.WAIT_SECONDS),
            )
            self._assert_failed_second_http_result(second_body, identity=second)
            self.assertFalse(first_future.done(), "first provider did not remain held after T1")
            self._assert_second_failed_without_t1(
                arranged.app_home,
                first=first,
                second=second,
                ownership_before=ownership,
                paths=paths,
            )

            c.release(paths.alias_a_provider_release)
            first_body = c.exact_start_result(
                self,
                first_future.result(timeout=c.WAIT_SECONDS),
            )
            self._assert_successful_first_http_result(first_body, identity=first)
            self._assert_settled_lifecycle(
                arranged.app_home,
                first=first,
                second=second,
                paths=paths,
                model_provider_call_count=arranged.provider_call_count,
            )
            self._assert_second_quarantine_cleared(client, identity=second)

            snapshot = c.logical_snapshot(arranged.app_home)
            first_duplicate = c.exact_start_result(
                self,
                c.start_run(client, packet=first_packet, idempotency_key=c.FIRST_KEY),
            )
            second_duplicate = c.exact_start_result(
                self,
                c.start_run(client, packet=second_packet, idempotency_key=c.SECOND_KEY),
            )
            self._assert_completed_duplicate(first_duplicate, identity=first)
            self._assert_failed_duplicate(second_duplicate)
            self.assertEqual(c.logical_snapshot(arranged.app_home), snapshot)
            self.assertEqual(c.call_count(paths.alias_a_dispatch_log), 1)
            self.assertEqual(c.call_count(paths.alias_b_dispatch_log), 0)
        finally:
            c.release(paths.first_agent_release)
            c.release(paths.second_agent_release)
            c.release(paths.alias_a_provider_release)
            for future in (first_future, second_future):
                if future is not None:
                    with suppress(Exception):
                        future.result(timeout=c.WAIT_SECONDS)
            pool.shutdown(wait=True, cancel_futures=True)

    def _resource_references(self, client: TestClient) -> dict[str, str]:
        response = client.get(
            c.OPTIONS_PATH,
            params={"agent_provider_id": AGENT_PROVIDER_ID},
            headers=c.authorization(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(payload["execution_profile"], c.PROFILE)
        self.assertEqual(payload["agent_provider_id"], AGENT_PROVIDER_ID)
        self.assertTrue(payload["memory_disabled_available"])
        self.assertEqual(payload["memory_bound_options"], [])
        self.assertIn(
            {
                "model_provider_id": model_fixtures.PROVIDER_ID,
                "model_id": model_fixtures.MODEL_ID,
                "model_provider_class": "deterministic_test",
                "model_data_egress_class": "none",
            },
            payload["model_options"],
        )
        resources = {
            option["descriptor"]["display_label"]: option["resource_reference"]
            for option in payload["computer_options"]
            if option["descriptor"]["display_label"] in {c.ALIAS_A_LABEL, c.ALIAS_B_LABEL}
        }
        self.assertEqual(set(resources), {c.ALIAS_A_LABEL, c.ALIAS_B_LABEL})
        self.assertNotEqual(resources[c.ALIAS_A_LABEL], resources[c.ALIAS_B_LABEL])
        return resources

    def _prepare_and_approve(
        self,
        client: TestClient,
        *,
        home: Path,
        resource_reference: str,
        goal: str,
    ) -> dict[str, object]:
        response = client.post(
            c.PREPARE_PATH,
            headers=c.authorization(),
            json=c.prepare_request(resource_reference=resource_reference, goal=goal),
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        exact = parse_sequential_run_prepare_result(payload)
        self.assertEqual(dict(exact.to_transport_payload()), payload)
        packet = dict(payload["challenge_packet"])
        terminal = c.ApprovalTerminal(packet)
        with patch.object(
            cli_approval,
            "open_local_computer_execution_controlling_terminal",
            return_value=terminal,
        ):
            approved = approve_sequential_run_challenge_from_local_controlling_terminal(home=home)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.state.value, "approved")
        self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 1))
        return packet

    def _assert_two_consumed_runs_before_t1(
        self,
        home: Path,
        *,
        first: c.RunIdentity,
        second: c.RunIdentity,
    ) -> None:
        self.assertNotEqual(first.resource_reference, second.resource_reference)
        self.assertNotEqual(first.computer_binding_digest, second.computer_binding_digest)
        expected_lock = computer_resource_physical_lock_id()
        self.assertEqual(first.physical_resource_lock_id, expected_lock)
        self.assertEqual(second.physical_resource_lock_id, expected_lock)
        with closing(connect_existing_database(database_path(home))) as connection:
            for identity in (first, second):
                self.assertEqual(c.job_run_states(connection, identity), ("running", "running"))
                self.assertEqual(
                    c.delegation_state(connection, identity),
                    ("active", 0, 1, None, None),
                )
                self.assertEqual(c.prefix_state(connection, identity), (0, None, None))
                self.assertEqual(c.run_move_count(connection, identity), 0)
                self.assertEqual(c.run_operation_count(connection, identity), 0)
            self.assertEqual(c.reservation_rows(connection), ())
            self.assertEqual(list_shared_quarantining_physical_resource_lock_ids(connection), ())
            self.assertEqual(
                c.idempotency_states(connection),
                ((c.FIRST_KEY, "in_progress"), (c.SECOND_KEY, "in_progress")),
            )

    def _assert_first_t1_and_second_pre_t1(
        self,
        home: Path,
        *,
        first: c.RunIdentity,
        second: c.RunIdentity,
    ) -> tuple[object, ...]:
        with closing(connect_existing_database(database_path(home))) as connection:
            self.assertEqual(c.job_run_states(connection, first), ("running", "running"))
            delegation = c.delegation_state(connection, first)
            self.assertEqual(delegation[:3], ("exhausted", 1, 2))
            self.assertIsNotNone(delegation[3])
            self.assertIsNone(delegation[4])
            prefix = c.prefix_state(connection, first)
            self.assertEqual(prefix, (1, c.move_id(connection, first), "running"))
            self.assertEqual(c.move_state(connection, first), "running")

            ownership = c.t1_ownership(connection, first)
            operation = ownership[1]
            self.assertEqual(operation[0], "intent_recorded")
            self.assertIsNone(operation[2])
            self.assertIsNone(operation[3])
            self.assertEqual(ownership[2][0], first.physical_resource_lock_id)
            self.assertEqual(ownership[2][2], operation[1])
            self.assertEqual(
                list_shared_quarantining_physical_resource_lock_ids(connection),
                (first.physical_resource_lock_id,),
            )

            self.assertEqual(c.job_run_states(connection, second), ("running", "running"))
            self.assertEqual(
                c.delegation_state(connection, second),
                ("active", 0, 1, None, None),
            )
            self.assertEqual(c.prefix_state(connection, second), (0, None, None))
            self.assertEqual(c.run_move_count(connection, second), 0)
            self.assertEqual(c.run_operation_count(connection, second), 0)
            self.assertEqual(c.computer_fact_counts(connection), (1, 0, 0))
            return ownership

    def _assert_failed_second_http_result(
        self,
        body: dict[str, object],
        *,
        identity: c.RunIdentity,
    ) -> None:
        self.assertEqual(body["state"], "failed")
        self.assertIs(body["lifecycle_present"], True)
        self.assertEqual(c.result_identity(body), identity.result_identity)
        self.assertEqual(body["reason_code"], "computer_resource_unavailable")
        self.assertIsNone(body["duplicate_state"])
        self.assertIs(body["resource_quarantined"], True)
        self.assertIsNone(body["response"])
        self.assertEqual(body["observation_lane_state"], "disabled")

    def _assert_second_failed_without_t1(
        self,
        home: Path,
        *,
        first: c.RunIdentity,
        second: c.RunIdentity,
        ownership_before: tuple[object, ...],
        paths: c.ContentionPaths,
    ) -> None:
        self.assertEqual(c.call_count(paths.alias_a_dispatch_log), 1)
        self.assertEqual(c.call_count(paths.alias_b_dispatch_log), 0)
        with closing(connect_existing_database(database_path(home))) as connection:
            self.assertEqual(c.job_run_states(connection, first), ("running", "running"))
            self.assertEqual(c.t1_ownership(connection, first), ownership_before)
            self.assertEqual(
                list_shared_quarantining_physical_resource_lock_ids(connection),
                (first.physical_resource_lock_id,),
            )
            self.assertEqual(c.job_run_states(connection, second), ("failed", "failed"))
            self.assertEqual(
                c.delegation_state(connection, second),
                ("closed", 0, 1, None, "run_failed"),
            )
            self.assertEqual(c.prefix_state(connection, second), (0, None, None))
            self.assertEqual(c.run_move_count(connection, second), 0)
            self.assertEqual(c.run_operation_count(connection, second), 0)
            self.assertEqual(c.computer_fact_counts(connection), (1, 0, 0))
            self.assertEqual(
                c.idempotency_states(connection),
                ((c.FIRST_KEY, "in_progress"), (c.SECOND_KEY, "failed")),
            )

    def _assert_successful_first_http_result(
        self,
        body: dict[str, object],
        *,
        identity: c.RunIdentity,
    ) -> None:
        self.assertEqual(body["state"], "succeeded")
        self.assertIs(body["lifecycle_present"], True)
        self.assertEqual(c.result_identity(body), identity.result_identity)
        self.assertIsNone(body["reason_code"])
        self.assertIsNone(body["duplicate_state"])
        self.assertIs(body["resource_quarantined"], False)
        self.assertEqual(body["observation_lane_state"], "disabled")
        response = body["response"]
        self.assertIsInstance(response, dict)
        assert isinstance(response, dict)
        self.assertEqual(response["job_id"], identity.job_id)
        self.assertEqual(response["run_id"], identity.run_id)
        self.assertEqual(response["move_count"], 1)
        self.assertIsNotNone(response["final_move_id"])
        self.assertEqual(
            response["output"],
            [{"type": "text", "text": "contention-first-run-completed"}],
        )

    def _assert_settled_lifecycle(
        self,
        home: Path,
        *,
        first: c.RunIdentity,
        second: c.RunIdentity,
        paths: c.ContentionPaths,
        model_provider_call_count: int,
    ) -> None:
        self.assertEqual(c.call_count(paths.alias_a_dispatch_log), 1)
        self.assertEqual(c.call_count(paths.alias_b_dispatch_log), 0)
        self.assertEqual(model_provider_call_count, 0)
        with closing(connect_existing_database(database_path(home))) as connection:
            self.assertEqual(c.job_run_states(connection, first), ("completed", "completed"))
            self.assertEqual(
                c.delegation_state(connection, first),
                ("closed", 1, 2, None, "run_completed"),
            )
            prefix = c.prefix_state(connection, first)
            self.assertEqual((prefix[0], prefix[2]), (1, "completed"))
            self.assertEqual(c.move_state(connection, first), "completed")
            operation = c.operation_state(connection, first)
            self.assertEqual(operation[:2], ("terminal_recorded", "launch_failed"))
            self.assertIsNotNone(operation[2])
            self.assertEqual(c.job_run_states(connection, second), ("failed", "failed"))
            self.assertEqual(c.run_move_count(connection, second), 0)
            self.assertEqual(c.run_operation_count(connection, second), 0)
            self.assertEqual(c.reservation_rows(connection), ())
            self.assertEqual(list_shared_quarantining_physical_resource_lock_ids(connection), ())
            self.assertEqual(c.computer_fact_counts(connection), (1, 1, 1))
            self.assertEqual(
                c.idempotency_records(connection),
                (
                    (c.FIRST_KEY, "completed", "", "", first.invocation_id),
                    (
                        c.SECOND_KEY,
                        "failed",
                        "agent_run_sequential_start",
                        "failed",
                        second.invocation_id,
                    ),
                ),
            )
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(
                [row[0] for row in connection.execute("PRAGMA quick_check").fetchall()],
                ["ok"],
            )
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def _assert_second_quarantine_cleared(
        self,
        client: TestClient,
        *,
        identity: c.RunIdentity,
    ) -> None:
        response = client.get(
            f"/api/v1/agent-runs/{identity.job_id}",
            headers=c.authorization(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(payload["classification"], "failed")
        self.assertEqual(payload["reason_code"], "computer_resource_unavailable")
        self.assertIs(payload["record"]["resource_quarantined"], False)

    def _assert_completed_duplicate(
        self,
        body: dict[str, object],
        *,
        identity: c.RunIdentity,
    ) -> None:
        self.assertEqual(body["state"], "duplicate_completed")
        self.assertIs(body["lifecycle_present"], True)
        self.assertEqual(c.result_identity(body), identity.result_identity)
        self.assertEqual(body["reason_code"], "duplicate_completed")
        self.assertEqual(body["duplicate_state"], "completed")
        self.assertIs(body["resource_quarantined"], False)
        self.assertIsNone(body["response"])
        self.assertEqual(body["observation_lane_state"], "disabled")

    def _assert_failed_duplicate(self, body: dict[str, object]) -> None:
        self.assertEqual(body["state"], "duplicate_failed")
        self.assertIs(body["lifecycle_present"], False)
        self.assertEqual(
            tuple(
                body[field]
                for field in (
                    "challenge_id",
                    "invocation_id",
                    "job_id",
                    "run_id",
                    "delegation_id",
                )
            ),
            (None, None, None, None, None),
        )
        self.assertEqual(body["reason_code"], "duplicate_failed")
        self.assertEqual(body["duplicate_state"], "failed")
        self.assertIs(body["resource_quarantined"], False)
        self.assertIsNone(body["response"])
        self.assertIsNone(body["observation_lane_state"])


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
    endpoint._storage_provider = sqlite_storage_provider(app_home)
    endpoint._expected_history = None
    endpoint._challenge_custody = _SlotCustody(slot)
    endpoint._live_inspector = SequentialHttpLiveInspector(
        storage_provider=sqlite_storage_provider(app_home), expected_history=None
    )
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
