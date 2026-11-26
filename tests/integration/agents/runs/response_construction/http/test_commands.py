from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident
from typing import Any, cast
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_module
from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    idempotency as construction_idempotency,
)
from branespace.app.services.agents.runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
    SequentialHttpResponseConstructionCommandUnavailable,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _SequentialHttpResponseConstructionResponseDestination,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerResourceResolverReference,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.response_construction.http.test_metadata_projection import (
    _BEFORE_EXPIRY,
    _http_fixture,
)
from tests.integration.agents.runs.response_construction.preparation.test_app_persistence import (
    _persist,
)
from tests.integration.agents.runs.sequential.admission.test_http_preparation import _proof
from tests.integration.agents.runs.sequential.execution.test_production_launch_failures import (
    _observe_without_held_phase,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import SelectedStandardAgentFixture
from tests.support.agents.storage_inspection.construction import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class SequentialResponseConstructionHttpCommandTests(unittest.TestCase):
    def test_duplicate_is_metadata_only_and_never_enters_live_owner(self) -> None:
        packet, plan, _result, challenge = _http_fixture()
        command = SequentialHttpResponseConstructionStartCommand(packet)
        key = "selected-v2-duplicate-command"
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            metadata = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=home,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )
            value = metadata.preflight_construction_start(
                command,
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key=key,
            )
            idempotency = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            idempotency.reserve_construction_start(
                value=value,
                idempotency_key=key,
                now=_BEFORE_EXPIRY,
            )
            custody = object.__new__(SequentialHttpChallengeCustodyManager)
            coordinator = SequentialHttpResponseConstructionCommandCoordinator(
                custody_manager=custody,
                idempotency_coordinator=idempotency,
                metadata_reader=metadata,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )

            with (
                patch.object(
                    SequentialHttpChallengeCustodyManager,
                    "preflight_response_construction_start",
                ) as live_preflight,
                patch.object(
                    SequentialHttpChallengeCustodyManager,
                    "start_response_construction",
                ) as live_start,
            ):
                prepared = coordinator.prepare_start(
                    command=command,
                    verified_authority_scope=plan.payload["authority_scope"],
                    idempotency_key=key,
                )
                command_input = coordinator.command_input_for_response_destination(prepared)
                destination = _open_sequential_http_response_construction_response_destination(
                    command_input=command_input
                )
                producer = _claim_sequential_http_response_construction_lane_producer(destination)
                coordinator.bind_response_destination(
                    prepared,
                    response_producer=producer,
                )
                foreign_destination = (
                    _open_sequential_http_response_construction_response_destination(
                        command_input=command_input
                    )
                )
                foreign_producer = _claim_sequential_http_response_construction_lane_producer(
                    foreign_destination
                )
                with self.assertRaises(SequentialHttpResponseConstructionCommandUnavailable):
                    coordinator.bind_response_destination(
                        prepared,
                        response_producer=foreign_producer,
                    )
                with self.assertRaises(SequentialHttpResponseConstructionCommandUnavailable):
                    coordinator.start(
                        prepared=prepared,
                        response_producer=foreign_producer,
                    )
                self.assertIsNone(
                    coordinator.start(
                        prepared=prepared,
                        response_producer=producer,
                    )
                )
                handoff = _claim_sequential_http_response_construction_handoff(destination)
                _acknowledge_sequential_http_response_construction_handoff(
                    destination,
                    handoff=handoff,
                )
                transport = handoff.take()

        live_preflight.assert_not_called()
        live_start.assert_not_called()
        self.assertEqual(transport.status_code, 202)
        self.assertEqual(transport.content_type, "application/json")
        self.assertEqual(transport.cache_control, "no-store")
        payload = json.loads(transport.body)
        result = parse_agent_run_sequential_response_construction_command_result(payload)
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        )
        self.assertIs(
            result.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.NOT_REPLAYED,
        )
        self.assertIsNone(result.disclosure)

    def test_app_request_thread_recovers_worker_publication_return_loss(self) -> None:
        packet, plan, _result, challenge = _http_fixture()
        command = SequentialHttpResponseConstructionStartCommand(packet)
        key = "selected-v2-app-thread-duplicate"
        lanes = SequentialHttpServerExecutionLanes(start_max_workers=1)
        try:
            with tempfile.TemporaryDirectory() as temporary:
                home = initialized_home(Path(temporary))
                _persist(home, challenge)
                metadata = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                    app_home=home,
                    timestamp_now=lambda: _BEFORE_EXPIRY,
                )
                value = metadata.preflight_construction_start(
                    command,
                    verified_authority_scope=plan.payload["authority_scope"],
                    idempotency_key=key,
                )
                idempotency = SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(home)
                )
                idempotency.reserve_construction_start(
                    value=value,
                    idempotency_key=key,
                    now=_BEFORE_EXPIRY,
                )
                custody = object.__new__(SequentialHttpChallengeCustodyManager)
                coordinator = SequentialHttpResponseConstructionCommandCoordinator(
                    custody_manager=custody,
                    idempotency_coordinator=idempotency,
                    metadata_reader=metadata,
                    timestamp_now=lambda: _BEFORE_EXPIRY,
                )
                endpoint = AppSequentialAgentRunsHttpEndpoint(
                    app_home=home,
                    storage_provider=sqlite_storage_provider(home),
                    plugin_source_roots=(),
                    mounted_runtime=cast(MountedPluginRuntime, object()),
                    authority_scope=plan.payload["authority_scope"],
                    challenge_custody=custody,
                    command_coordinator=cast(Any, object()),
                    response_construction_command_coordinator=coordinator,
                    execution_lanes=lanes,
                    shell_origin=None,
                )
                request_thread = get_ident()
                worker_threads: list[int] = []
                exact_start = SequentialHttpResponseConstructionCommandCoordinator.start

                def record_worker(
                    value: SequentialHttpResponseConstructionCommandCoordinator,
                    **kwargs: object,
                ) -> None:
                    worker_threads.append(get_ident())
                    exact_start(value, **kwargs)  # type: ignore[arg-type]
                    raise KeyboardInterrupt("simulated status return loss")

                with (
                    patch.object(
                        SequentialHttpChallengeCustodyManager,
                        "preflight_response_construction_start",
                    ) as live_preflight,
                    patch.object(
                        SequentialHttpChallengeCustodyManager,
                        "start_response_construction",
                    ) as live_start,
                    patch.object(
                        SequentialHttpResponseConstructionCommandCoordinator,
                        "start",
                        new=record_worker,
                    ),
                ):
                    handoff = asyncio.run(
                        endpoint.start_response_construction(
                            authority_scope=plan.payload["authority_scope"],
                            idempotency_key=key,
                            challenge_packet_payload=packet.to_transport_payload(),
                        )
                    )
                transport = handoff.take()

            live_preflight.assert_not_called()
            live_start.assert_not_called()
            self.assertEqual(len(worker_threads), 1)
            self.assertNotEqual(worker_threads[0], request_thread)
            self.assertEqual(transport.status_code, 202)
            self.assertEqual(transport.cache_control, "no-store")
            result = parse_agent_run_sequential_response_construction_command_result(
                json.loads(transport.body)
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
            )
        finally:
            lanes.begin_shutdown()
            lanes.close_after_custody_settlement()

    def test_metadata_deposit_and_publish_return_loss_replays_same_destination(self) -> None:
        def interrupt_after(exact_method):
            interrupted = False

            def replacement(destination: object, **values: object) -> None:
                nonlocal interrupted
                exact_method(destination, **values)
                if not interrupted:
                    interrupted = True
                    raise KeyboardInterrupt("simulated publication return loss")

            return replacement, lambda: interrupted

        for method_name in ("_deposit_from_producer", "_publish_from_producer"):
            with self.subTest(method=method_name), tempfile.TemporaryDirectory() as temporary:
                packet, plan, _result, challenge = _http_fixture()
                command = SequentialHttpResponseConstructionStartCommand(packet)
                key = f"selected-v2-{method_name}-return-loss"
                home = initialized_home(Path(temporary))
                _persist(home, challenge)
                metadata = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                    app_home=home,
                    timestamp_now=lambda: _BEFORE_EXPIRY,
                )
                value = metadata.preflight_construction_start(
                    command,
                    verified_authority_scope=plan.payload["authority_scope"],
                    idempotency_key=key,
                )
                idempotency = SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(home)
                )
                idempotency.reserve_construction_start(
                    value=value,
                    idempotency_key=key,
                    now=_BEFORE_EXPIRY,
                )
                coordinator = SequentialHttpResponseConstructionCommandCoordinator(
                    custody_manager=object.__new__(SequentialHttpChallengeCustodyManager),
                    idempotency_coordinator=idempotency,
                    metadata_reader=metadata,
                    timestamp_now=lambda: _BEFORE_EXPIRY,
                )
                prepared = coordinator.prepare_start(
                    command=command,
                    verified_authority_scope=plan.payload["authority_scope"],
                    idempotency_key=key,
                )
                command_input = coordinator.command_input_for_response_destination(prepared)
                destination = _open_sequential_http_response_construction_response_destination(
                    command_input=command_input
                )
                producer = _claim_sequential_http_response_construction_lane_producer(destination)
                coordinator.bind_response_destination(
                    prepared,
                    response_producer=producer,
                )
                exact_method = getattr(
                    _SequentialHttpResponseConstructionResponseDestination,
                    method_name,
                )
                replacement, was_interrupted = interrupt_after(exact_method)
                with patch.object(
                    _SequentialHttpResponseConstructionResponseDestination,
                    method_name,
                    new=replacement,
                ):
                    self.assertIsNone(
                        coordinator.start(
                            prepared=prepared,
                            response_producer=producer,
                        )
                    )
                self.assertTrue(was_interrupted())
                handoff = _claim_sequential_http_response_construction_handoff(destination)
                _acknowledge_sequential_http_response_construction_handoff(
                    destination,
                    handoff=handoff,
                )
                result = parse_agent_run_sequential_response_construction_command_result(
                    json.loads(handoff.take().body)
                )
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
                )

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_fork_child_rejects_prepared_start_before_parent_held_lock(self) -> None:
        packet, plan, _result, challenge = _http_fixture()
        command = SequentialHttpResponseConstructionStartCommand(packet)
        key = "selected-v2-fork-held-command"
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            metadata = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=home,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )
            value = metadata.preflight_construction_start(
                command,
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key=key,
            )
            idempotency = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            idempotency.reserve_construction_start(
                value=value,
                idempotency_key=key,
                now=_BEFORE_EXPIRY,
            )
            custody = object.__new__(SequentialHttpChallengeCustodyManager)
            coordinator = SequentialHttpResponseConstructionCommandCoordinator(
                custody_manager=custody,
                idempotency_coordinator=idempotency,
                metadata_reader=metadata,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )
            prepared = coordinator.prepare_start(
                command=command,
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key=key,
            )
            command_input = coordinator.command_input_for_response_destination(prepared)
            destination = _open_sequential_http_response_construction_response_destination(
                command_input=command_input
            )
            producer = _claim_sequential_http_response_construction_lane_producer(destination)
            coordinator.bind_response_destination(
                prepared,
                response_producer=producer,
            )
            with prepared._lock:
                child = os.fork()
                if child == 0:
                    try:
                        coordinator.start(
                            prepared=prepared,
                            response_producer=producer,
                        )
                    except BaseException:
                        os._exit(0)
                    os._exit(1)
                _, status = os.waitpid(child, 0)
            self.assertTrue(os.WIFEXITED(status))
            self.assertEqual(os.WEXITSTATUS(status), 0)
            self.assertIsNone(
                coordinator.start(
                    prepared=prepared,
                    response_producer=producer,
                )
            )
            handoff = _claim_sequential_http_response_construction_handoff(destination)
            _acknowledge_sequential_http_response_construction_handoff(
                destination,
                handoff=handoff,
            )
            self.assertEqual(handoff.take().status_code, 202)


class SelectedResponseConstructionContract(SelectedStandardAgentFixture):
    def approve_response(self, *, response_operator=False):
        client, prepared_payload, model, headers = self.prepare_response_construction(
            response_operator=response_operator
        )
        prepared = parse_sequential_run_response_construction_prepare_result(prepared_payload)
        packet = prepared.challenge_packet
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            challenge = storage.sequential_challenges.get(packet.challenge_id)
        self.assertIs(challenge.state, SequentialRunSupervisedChallengeState.PREPARED)
        proof = _proof(
            challenge=challenge,
            session=self.presenter,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        approval = client.post(
            f"/api/v1/agent-runs/sequential/challenges/{packet.challenge_id}/approval-decisions",
            headers=headers,
            json={
                "schema_id": "agent.run.approval_decision.sequential_trusted_host.v2",
                "schema_version": 2,
                "challenge_packet": prepared_payload["challenge_packet"],
                "decision": "approve",
                "presenter_proof": proof.to_payload(),
            },
        )
        self.assertEqual(approval.status_code, 200, "selected v2 HTTP approval failed")
        self.assertEqual(approval.json()["state"], "approved")
        return client, prepared_payload, model, headers, packet

    def test_selected_response_releases_once_and_replay_is_content_free(self):
        client, prepared_payload, model, headers, packet = self.approve_response()
        start_headers = {**headers, "Idempotency-Key": "selected-response-construction"}
        started = client.post(
            "/api/v1/agent-runs/sequential",
            headers=start_headers,
            json=prepared_payload["challenge_packet"],
        )
        self.assertEqual(started.status_code, 200, "selected v2 HTTP start failed")
        result = parse_agent_run_sequential_response_construction_command_result(started.json())
        self.assertIs(
            result.state, AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
        )
        self.assertIs(
            result.disclosure_disposition, AgentRunSequentialDisclosureDisposition.RELEASED
        )
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertIs(
                storage.sequential_challenges.get(packet.challenge_id).state,
                SequentialRunSupervisedChallengeState.CONSUMED,
            )
            before = storage.events.list_events()
        duplicate = client.post(
            "/api/v1/agent-runs/sequential",
            headers=start_headers,
            json=prepared_payload["challenge_packet"],
        )
        replay = parse_agent_run_sequential_response_construction_command_result(duplicate.json())
        self.assertIs(
            replay.state,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        )
        self.assertIsNone(replay.disclosure)
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)

    def start_response(self, client, payload, headers):
        return client.post(
            "/api/v1/agent-runs/sequential",
            headers={**headers, "Idempotency-Key": "selected-response-construction"},
            json=payload["challenge_packet"],
        )

    def test_initial_resolver_revocation_blocks_lifecycle_and_model_dispatch(self):
        client, payload, model, headers, packet = self.approve_response()
        calls = tuple(model.server.calls)

        def revoke(custody, provider):
            child = custody._composition.model.child
            with provider.session() as writer:
                result = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=child.caller_activation.plugin_id,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=child.authority_scope.schema_id,
                    authority_scope_digest=child.authority_scope.digest,
                    actor_id="fixture.operator",
                )
            self.assertTrue(result.grant_found)
            self.assertFalse(result.already_revoked)

        with _initial_resolver_callback(self, revoke):
            response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["state"], "approval_denied")
        self.assertEqual(tuple(model.server.calls), calls)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            challenge = storage.sequential_challenges.get(packet.challenge_id)
            self.assertIs(challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertEqual(storage.runtime.list_jobs(), ())
            self.assertEqual(
                storage.events.list_events_by_type(event_types=("kernel.run.created",)),
                (),
            )

    def test_unrelated_durable_write_during_initial_resolver_does_not_reject_run(self):
        client, payload, _, headers, _ = self.approve_response()

        def write_unrelated(_custody, provider):
            with provider.session() as writer, writer.transaction() as scope:
                writer.runtime_commands.create_job_in_current_transaction(
                    scope=scope,
                    job_type="fixture.unrelated",
                    payload={},
                    actor_id="fixture.operator",
                )

        with _initial_resolver_callback(self, write_unrelated):
            response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "succeeded")

    def test_runtime_change_during_initial_resolver_invalidates_before_lifecycle(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        client, payload, model, headers, packet = self.approve_response()
        calls = tuple(model.server.calls)

        def disable_resource(custody, provider):
            composition = custody._composition
            disable_plugin(
                home=composition.app_home,
                storage_provider=provider,
                plugin_source_roots=composition.source_roots,
                plugin_id=composition.binding.computer_binding["provider_plugin_id"],
                command_origin="local.cli",
                actor_id="fixture.operator",
            )

        with _initial_resolver_callback(self, disable_resource):
            response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(tuple(model.server.calls), calls)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            challenge = storage.sequential_challenges.get(packet.challenge_id)
            self.assertIs(challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertEqual(challenge.invalidation_code.value, "generation_changed")
            self.assertEqual(storage.runtime.list_jobs(), ())

    def test_selected_operator_transforms_only_the_one_time_disclosure(self):
        client, payload, model, headers, _ = self.approve_response(response_operator=True)
        model.server.response_text = "Inspect https://response.invalid/private-canary carefully."
        response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 200)
        result = parse_agent_run_sequential_response_construction_command_result(response.json())
        self.assertIs(
            result.state, AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
        )
        self.assertEqual(
            result.disclosure.payload["blocks"][0]["text"], "Inspect [link removed] carefully."
        )
        self.assertNotIn("private-canary", response.text)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
            self.assertNotIn("private-canary", repr(before))
            self.assertNotIn("Inspect [link removed]", repr(before))
        replay = self.start_response(client, payload, headers)
        self.assertEqual(replay.status_code, 200)
        self.assertIsNone(replay.json()["disclosure"])
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)

    def test_selected_known_launch_failure_records_memory_once_without_disclosure(self):
        client, payload, model, headers, packet = self.approve_response()
        with (
            _observe_without_held_phase(self),
            patch.object(
                worker_module, "_seal_launch", side_effect=ValueError("synthetic failure")
            ),
        ):
            response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 200)
        result = parse_agent_run_sequential_response_construction_command_result(response.json())
        self.assertIs(result.state, AgentRunSequentialResponseConstructionCommandResultState.FAILED)
        self.assertIsNone(result.disclosure)
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            challenge = storage.sequential_challenges.get(packet.challenge_id)
            run = storage.runtime.get_run(challenge.payload["run_id"])
            self.assertIs(run.state, RunState.FAILED)
            self.assertEqual(storage.runtime.list_moves_for_run(run.id), ())
            before = storage.events.list_events()
        replay = self.start_response(client, payload, headers)
        self.assertEqual(replay.status_code, 200)
        self.assertIsNone(replay.json()["disclosure"])
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)

    def test_selected_release_readback_loss_never_discloses_or_reexecutes(self):
        client, payload, model, headers, packet = self.approve_response()
        model.server.response_text = "withheld-response-canary"
        with patch.object(
            construction_idempotency,
            "read_command_idempotency",
            side_effect=RuntimeError("synthetic read failure"),
        ):
            response = self.start_response(client, payload, headers)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("withheld-response-canary", response.text)
        self.assertIsNone(response.json().get("disclosure"))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            challenge = storage.sequential_challenges.get(packet.challenge_id)
            self.assertIs(
                storage.runtime.get_run(challenge.payload["run_id"]).state, RunState.COMPLETED
            )
            before = storage.events.list_events()
        replay = self.start_response(client, payload, headers)
        self.assertEqual(replay.status_code, 200)
        result = parse_agent_run_sequential_response_construction_command_result(replay.json())
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        )
        self.assertIsNone(result.disclosure)
        self.assertEqual(model.server.retention_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)


@contextmanager
def _initial_resolver_callback(case, callback):
    inspect = SequentialRunResponseConstructionInitialCurrentnessCustody.inspect_before_consumption
    prepare = (
        SequentialRunResponseConstructionInitialCurrentnessCustody.prepare_computer_for_consumption
    )
    resolve = ComputerResourceResolverReference.resolve
    invoked = []

    def inspect_boundary(custody, **arguments):
        with patch.object(
            ComputerResourceResolverReference,
            "resolve",
            side_effect=AssertionError("Resource resolver entered an initialization writer"),
        ):
            return inspect(custody, **arguments)

    def prepare_boundary(custody, **arguments):
        provider = custody._storage_inputs(custody._composition.app_home)["storage_provider"]

        def resolved(resolver):
            physical = getattr(provider, "connection_owner", None)
            if physical is not None:
                case.assertEqual(physical.state().active, 0)
            result = resolve(resolver)
            if not invoked:
                callback(custody, provider)
                invoked.append(True)
            return result

        with patch.object(ComputerResourceResolverReference, "resolve", resolved):
            return prepare(custody, **arguments)

    with (
        patch.object(
            SequentialRunResponseConstructionInitialCurrentnessCustody,
            "inspect_before_consumption",
            inspect_boundary,
        ),
        patch.object(
            SequentialRunResponseConstructionInitialCurrentnessCustody,
            "prepare_computer_for_consumption",
            prepare_boundary,
        ),
    ):
        yield
    case.assertEqual(invoked, [True])


class SQLiteSelectedResponseConstructionTests(
    SelectedResponseConstructionContract, unittest.TestCase
):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedResponseConstructionTests(
    SelectedResponseConstructionContract, unittest.TestCase
):
    setUp = runtime_fixture.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen


if __name__ == "__main__":
    unittest.main()
