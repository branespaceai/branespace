from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import get_ident
from typing import Any, cast
from unittest.mock import patch

from branespace.app.server.features.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
    SequentialHttpResponseConstructionCommandUnavailable,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _SequentialHttpResponseConstructionResponseDestination,
)
from branespace.app.services.agent_runs.sequential.sqlite_http_response_construction_metadata import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from tests.integration.agents.runs.test_sequential_response_construction_challenge_app_persistence import (
    _persist,
)
from tests.integration.agents.runs.test_sequential_response_construction_http_metadata_projection import (
    _BEFORE_EXPIRY,
    _http_fixture,
)
from tests.support.substrate.home import initialized_home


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
            idempotency = SequentialHttpIdempotencyCoordinator(home=home)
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
                idempotency = SequentialHttpIdempotencyCoordinator(home=home)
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
                idempotency = SequentialHttpIdempotencyCoordinator(home=home)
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
            idempotency = SequentialHttpIdempotencyCoordinator(home=home)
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


if __name__ == "__main__":
    unittest.main()
