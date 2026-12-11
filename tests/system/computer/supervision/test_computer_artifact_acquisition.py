from __future__ import annotations

import base64
import hashlib
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch

from branespace.app.runtime.computer import acquisition_protocol
from branespace.app.runtime.computer.recipe import ComputerSupervisorLaunchRecipe
from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
)
from branespace.app.runtime.computer.wire import _ComputerSupervisorWireError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
    ComputerArtifactAcquisitionRequest,
)
from tests.support.computer.supervision import supervisor as support

_ACQUISITION_ID = support._PROVIDER_ID + ".artifacts"


def _fixture(mode: str):
    source = (
        support._runtime_source()
        + f"""
from branespace.plugin_api.contracts.computer.artifact_acquisition_v1 import ComputerArtifactAcquisitionResponse
import base64, hashlib

def acquire(request, context):
    if {mode!r} == 'raises':
        raise RuntimeError('private-provider-acquisition-error')
    if {mode!r} == 'cancel':
        while not context.cancellation_requested():
            time.sleep(0.002)
        return ComputerArtifactAcquisitionResponse({{'schema_version':1,'outcome':'unavailable','reason':'cancelled'}})
    if {mode!r} == 'unavailable':
        return ComputerArtifactAcquisitionResponse({{
            'schema_version':1,'outcome':'unavailable','reason':'file_unavailable'}})
    content = b'x' * 2200000
    return ComputerArtifactAcquisitionResponse({{'schema_version':1,'outcome':'acquired','artifact':{{
        'display_name':'fixture.bin','media_type':'application/octet-stream',
        'size_bytes':len(content),'sha256':'sha256:'+hashlib.sha256(content).hexdigest(),
        'data_base64':base64.b64encode(content).decode('ascii'),
    }}}})

_register_execution = register
def register(context):
    _register_execution(context)
    context.declare_computer_artifact_acquisition(
        provider_id=PROVIDER_ID, acquisition_provider_id={_ACQUISITION_ID!r},
        steward_plugin_id={COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID!r},
        contract_id={COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID!r},
        contract_digest={COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST!r}, handler=acquire)
"""
    )
    with patch.object(support, "_runtime_source", return_value=source):
        fixture = support._SupervisorFixture()
    old = fixture.recipe
    fixture.recipe = ComputerSupervisorLaunchRecipe(
        provider_id=old.provider_id,
        provider_plugin_id=old.provider_plugin_id,
        capability_name=old.capability_name,
        activated_manifest_digest=old.activated_manifest_digest,
        runtime_artifact_revision=old.runtime_artifact_revision,
        runtime_artifact_paths=old.runtime_artifact_paths,
        runtime_entrypoint=old.runtime_entrypoint,
        steward_plugin_id=old.steward_plugin_id,
        contract_id=old.contract_id,
        contract_digest=old.contract_digest,
        artifact_acquisition_provider_id=_ACQUISITION_ID,
    )
    return fixture


class ComputerArtifactSupervisorTests(unittest.TestCase):
    def _start(self, mode):
        fixture = _fixture(mode)
        self.addCleanup(fixture.close)
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        self.addCleanup(manager.close)
        proxy = manager.launch(
            recipe=fixture.recipe,
            mounted_resource=fixture.mounted,
            binding=fixture.binding,
            declaration=fixture.declaration,
        )
        return proxy, proxy.freeze_for_operation(support._OPERATION_ID)

    def _invoke(self, lease, **overrides):
        kwargs = dict(
            request=ComputerArtifactAcquisitionRequest(
                {"schema_version": 1, "path": "/private/synthetic-fixture"}
            ),
            maximum_bytes=3_000_000,
            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
        )
        return lease.acquire_artifact(**(kwargs | overrides))

    def test_acquisition_has_separate_large_frame_and_is_one_use(self):
        proxy, lease = self._start("acquired")
        result = self._invoke(lease)
        artifact = result.payload["artifact"]
        self.assertEqual(base64.b64decode(artifact["data_base64"]), b"x" * 2_200_000)
        self.assertEqual(
            artifact["sha256"], "sha256:" + hashlib.sha256(b"x" * 2_200_000).hexdigest()
        )
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease)

    def test_idle_wait_does_not_consume_the_incoming_frame_deadline(self):
        proxy, lease = self._start("unavailable")
        self.addCleanup(lease.close)
        specification = proxy._specification
        request = ComputerArtifactAcquisitionRequest({"schema_version": 1, "path": "/fixture"})
        deadline = time.monotonic_ns() + 5_000_000_000
        body = acquisition_protocol.acquisition_request_body(
            proxy._identity,
            operation_id=support._OPERATION_ID,
            acquisition_provider_id=_ACQUISITION_ID,
            request=request,
            maximum_bytes=1024,
            deadline_monotonic_ns=deadline,
        )
        encoded = canonical_json_bytes(
            {"kind": acquisition_protocol.ACQUISITION_REQUEST_KIND, "body": body}
        )
        reader, writer = socket.socketpair()
        with (
            reader,
            writer,
            patch.object(
                acquisition_protocol, "_COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS", 100_000_000
            ),
        ):
            delivery = threading.Timer(
                0.3, writer.sendall, (len(encoded).to_bytes(4, "big") + encoded,)
            )
            delivery.start()
            try:
                received = acquisition_protocol.receive_computer_operation(
                    reader,
                    identity=proxy._identity,
                    limits=specification.declaration.limits,
                    recipe=specification.recipe,
                )
            finally:
                delivery.cancel()
                delivery.join()
        operation_id, received_request, received_deadline, maximum_bytes = received
        self.assertEqual(operation_id, support._OPERATION_ID)
        self.assertEqual(received_request.path, request.path)
        self.assertEqual((received_deadline, maximum_bytes), (deadline, 1024))

    def test_incomplete_operation_frame_and_closed_parent_channel_are_rejected(self):
        for close_writer in (False, True):
            reader, writer = socket.socketpair()
            with (
                self.subTest(close_writer=close_writer),
                reader,
                writer,
                patch.object(
                    acquisition_protocol, "_COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS", 20_000_000
                ),
            ):
                if close_writer:
                    writer.close()
                else:
                    writer.sendall(b"\x00")
                with self.assertRaises(_ComputerSupervisorWireError):
                    acquisition_protocol.receive_computer_operation(
                        reader, identity=None, limits=None, recipe=None
                    )

    def test_known_unavailable_remains_known_and_has_no_bytes(self):
        proxy, lease = self._start("unavailable")
        result = self._invoke(lease)
        self.assertEqual(
            dict(result.payload),
            {"schema_version": 1, "outcome": "unavailable", "reason": "file_unavailable"},
        )
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_exact_cancellation_signal_preserves_known_response(self):
        proxy, lease = self._start("cancel")
        started = time.monotonic()
        result = self._invoke(
            lease, cancellation_requested=lambda: time.monotonic() - started > 0.05
        )
        self.assertEqual(result.payload["reason"], "cancelled")
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_fast_fragments_share_a_cancellation_poll_and_completion_checks_again(self):
        from branespace.app.runtime.computer.wire import _COMPUTER_SUPERVISOR_POLL_QUANTUM_NS

        proxy, lease = self._start("acquired")
        clock = time.monotonic_ns()
        polls = []
        receive = acquisition_protocol._receive_envelope

        def check():
            polls.append(clock)
            return False

        def fragmented(*args, cancellation_requested, **kwargs):
            nonlocal clock
            self.assertEqual(polls, [clock])  # Before sending the request.
            for _ in range(100):
                self.assertFalse(cancellation_requested())
            self.assertEqual(polls, [clock])
            clock += _COMPUTER_SUPERVISOR_POLL_QUANTUM_NS
            self.assertFalse(cancellation_requested())
            self.assertEqual(len(polls), 2)
            return receive(*args, cancellation_requested=cancellation_requested, **kwargs)

        with (
            patch.object(acquisition_protocol, "monotonic_ns", side_effect=lambda: clock),
            patch.object(acquisition_protocol, "_receive_envelope", fragmented),
        ):
            result = self._invoke(lease, cancellation_requested=check)
        self.assertEqual(result.outcome, "acquired")
        self.assertEqual(len(polls), 3)
        self.assertEqual(polls[-2:], [clock, clock])
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_failed_final_turn_check_withholds_a_received_artifact(self):
        proxy, lease = self._start("acquired")
        received = False
        receive = acquisition_protocol._receive_envelope

        def complete(*args, **kwargs):
            nonlocal received
            result = receive(*args, **kwargs)
            received = True
            return result

        def check():
            if received:
                raise RuntimeError("turn read unavailable")
            return False

        with (
            patch.object(acquisition_protocol, "_receive_envelope", complete),
            self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
        ):
            self._invoke(lease, cancellation_requested=check)
        self.assertTrue(received)
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_provider_failure_is_sanitized_unknown_and_cannot_repeat(self):
        proxy, lease = self._start("raises")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
            self._invoke(lease)
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)
        self.assertNotIn("private-provider", str(raised.exception))
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease)

    def test_overbound_provider_response_never_escapes_as_partial_success(self):
        proxy, lease = self._start("acquired")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            self._invoke(lease, maximum_bytes=1024)
        self.assertTrue(proxy._custody.snapshot().was_host_reaped)

    def test_response_correlation_checks_every_identity_field(self):
        proxy, lease = self._start("unavailable")
        identity = acquisition_protocol.acquisition_identity(
            proxy._identity,
            operation_id=support._OPERATION_ID,
            acquisition_provider_id=_ACQUISITION_ID,
        )
        body = identity | {
            "response": {"schema_version": 1, "outcome": "unavailable", "reason": "changed"}
        }
        for key in identity:
            with self.subTest(key=key), self.assertRaises(ValueError):
                acquisition_protocol.parse_acquisition_response(
                    body | {key: "drift"},
                    identity=proxy._identity,
                    operation_id=support._OPERATION_ID,
                    acquisition_provider_id=_ACQUISITION_ID,
                    maximum_bytes=1024,
                )
        lease.close()

    @unittest.skipIf(os.name == "nt", "POSIX supervised argv producer")
    def test_real_supervised_producer_dynamic_filename_publishes_into_object_store(self):
        import shutil
        import tempfile
        import uuid
        from contextlib import closing
        from pathlib import Path

        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.app.services.agents.sessions.context.operation_workspace import (
            AgentSessionOperationWorkspace,
            merge_agent_session_output_drafts,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.data_layer.sqlite.database.manager import connect_database, database_path
        from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
        from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
            AgentRunNativeImageArtifactDrafts,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
        from branespace.kernel.domain.computer.resources.computer_resources import (
            COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            ComputerExecutionRequest,
        )
        from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
        from branespace.kernel.domain.substrate.objects import ObjectId
        from tests.support.agents.runs.session_service import (
            AUTHORITY_SCOPE,
            CORE_PLUGIN_SOURCE_ROOT,
            WEB_PRESENTER_SESSION_ID,
            _create_qwen_sequential_preset,
            configured_service,
        )

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        service, preset_id, preset_revision = configured_service(
            Path(temporary.name) / "session-home"
        )
        self.addCleanup(service.close)
        sequential = _create_qwen_sequential_preset(service)
        created = service.create_session(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="supervised-dynamic-producer-create",
        )
        submitted = service.submit_turn(
            session_id=created.session.session_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            sequential_preset_id=sequential.preset_id,
            sequential_preset_revision=sequential.revision,
            web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
            web_presenter_preacceptance=lambda _limits: None,
            model_id=None,
            text_blocks=("Generate a dynamically named report file.",),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="supervised-dynamic-producer-submit",
        ).turn
        generation_id = new_worker_generation_id()
        claimed = service.claim_next_turn(generation_id=generation_id)
        self.assertIsNotNone(claimed)
        assert claimed is not None

        workspace = AgentSessionOperationWorkspace.prepare(
            home=service.app_home,
            turn_id=claimed.turn_id,
            attachments=(),
        )

        supervisor_fixture = support._SupervisorFixture(real_subprocess_execution=True)
        self.addCleanup(supervisor_fixture.close)
        manager = ComputerProviderSupervisorManager(app_home=supervisor_fixture.app_home)
        self.addCleanup(manager.close)
        proxy = manager.launch(
            recipe=supervisor_fixture.recipe,
            mounted_resource=supervisor_fixture.mounted,
            binding=supervisor_fixture.binding,
            declaration=supervisor_fixture.declaration,
        )
        lease = proxy.freeze_for_operation(support._OPERATION_ID)
        self.addCleanup(lease.close)
        expected_bytes = b"Supervised dynamic artifact output.\n"
        response = lease.invoke(
            request=ComputerExecutionRequest.from_payload(
                {
                    "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                    "executable": "/bin/sh",
                    "arguments": [
                        "-c",
                        (
                            'set -eu; umask 077; name="generated-$$.txt"; '
                            'printf "%s\\n" "Supervised dynamic artifact output." > "$name"'
                        ),
                    ],
                    "cwd": os.fspath(workspace.outputs),
                },
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            ),
            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
            limits=supervisor_fixture.declaration.limits,
        )
        self.assertEqual(response.outcome, "completed")
        self.assertEqual(
            dict(response.payload["termination"]),
            {"kind": "exit_code", "code": 0},
        )

        (produced_output,) = workspace.outputs.iterdir()
        drafts = workspace.collect_output_drafts()
        self.assertEqual(len(drafts), 1)
        dynamic_name = produced_output.name
        self.assertEqual(drafts[0].display_name, dynamic_name)
        self.assertRegex(dynamic_name, r"^generated-[1-9][0-9]*\.txt$")
        self.assertEqual(drafts[0].media_type, "text/plain")
        self.assertEqual(drafts[0].content, expected_bytes)

        with closing(connect_database(database_path(service.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.create_job(job_type="test.supervised.producer", payload={})
            run = runtime.create_run(job_id=job.id)
            move = runtime.create_move(run_id=run.id, move_type="agent.test.output", payload={})
            connection.commit()

        with patch(
            "branespace.app.services.agents.sessions.lifecycle.completion."
            "_require_proven_sequential_completion"
        ) as proof:
            service.complete_sequential_turn(
                claimed=claimed,
                generation_id=generation_id,
                response_payload={
                    "schema_id": "agent.run.sequential.response.v1",
                    "schema_version": 1,
                    "job_id": job.id,
                    "run_id": run.id,
                    "move_count": 1,
                    "final_move_id": move.id,
                    "output": [{"type": "text", "text": "Published dynamic artifact."}],
                },
                agent_run_invocation_id=str(uuid.uuid4()),
                artifacts=merge_agent_session_output_drafts(
                    workspace=drafts,
                    generated=AgentRunNativeImageArtifactDrafts(),
                ),
            )
        proof.assert_called_once()

        shutil.rmtree(workspace.root)
        self.assertFalse(workspace.outputs.exists())

        reopened_service = AgentSessionService(
            app_home=service.app_home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
        )
        self.addCleanup(reopened_service.close)
        reopened = reopened_service.get_turn(
            session_id=submitted.session_id,
            turn_id=submitted.turn_id,
        )
        self.assertIsNone(reopened.output_artifacts_error)
        self.assertEqual(len(reopened.output_artifacts), 1)
        published_artifact = reopened.output_artifacts[0]
        self.assertEqual(published_artifact.display_name, dynamic_name)
        self.assertEqual(published_artifact.media_type, "text/plain")
        self.assertEqual(published_artifact.size_bytes, len(expected_bytes))
        readback = reopened_service.read_artifact_content(
            session_id=submitted.session_id,
            turn_id=submitted.turn_id,
            artifact_version_id=published_artifact.artifact_version_id,
        )
        self.assertEqual(readback.display_name, dynamic_name)
        self.assertEqual(readback.content, expected_bytes)
        stored = LocalObjectStore(root=service.app_home / "objects").get(
            ObjectId(published_artifact.content_object_id)
        )
        self.assertEqual(stored, expected_bytes)
