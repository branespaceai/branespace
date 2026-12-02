"""Sequential Agent worker process ownership on a real Windows kernel."""

from __future__ import annotations

import os
import socket
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import protocol
from branespace.app.runtime.agent_worker.recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import _semantic_input
from tests.integration.extensions.runtime_core.test_plugin_windows_artifacts import (
    _restore_fixture_acl,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe

_SIMPLE = """def handle(request, context):
    return {"schema_version": 1, "output": [{"type": "text", "text": "completed"}]}
"""


class WindowsWorkerHandshakeTests(unittest.TestCase):
    def test_valid_ready_frame_round_trips_with_the_original_windows_home(self):
        recipe = AgentRunSequentialWorkerLaunchRecipe(
            provider_id="ai.example.worker.agent_run",
            provider_plugin_id="ai.example.worker",
            activated_manifest_digest="sha256:" + "a" * 64,
            runtime_artifact_revision="sha256:" + "d" * 64,
            runtime_artifact_paths=("sequential.py",),
            staged_module_name="sequential",
            handler_name="handle",
        )
        with patch.object(protocol, "Path", PureWindowsPath):
            launch = protocol._seal_launch(
                app_home=PureWindowsPath("C:/QA/workspace"),
                recipe=recipe,
                launch_nonce=str(uuid4()),
                parent_pid=os.getpid(),
            )
            identity = protocol._identity_for_launch(launch, worker_generation_id=str(uuid4()))
            writer, reader = socket.socketpair()
            with writer, reader:
                deadline = time.monotonic_ns() + 2_000_000_000
                protocol._send_handshake(writer, identity, deadline_monotonic_ns=deadline)
                observed = protocol._receive_handshake(
                    reader, app_home=launch.app_home, deadline_monotonic_ns=deadline
                )
            protocol._require_expected_identity(observed, identity)
            other = protocol._identity_for_launch(launch, worker_generation_id=str(uuid4()))
            with self.assertRaises(ValueError):
                protocol._require_expected_identity(observed, other)


@unittest.skipUnless(sys.platform == "win32", "requires real Windows worker handle ownership")
class WindowsSequentialAgentWorkerTests(unittest.TestCase):
    @contextmanager
    def _recipe(self, source: str):
        # The hosted runner's general TEMP can be ReFS. Runtime snapshots require NTFS.
        with TemporaryDirectory(dir=Path(os.environ["LOCALAPPDATA"]) / "Temp") as temporary:
            home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            stage = (
                home
                / "runtime_artifacts"
                / recipe.runtime_artifact_revision.removeprefix("sha256:")
            )
            try:
                yield home, recipe
            finally:
                _restore_fixture_acl(stage, ("sequential.py",))

    def test_exact_handshake_semantic_result_no_unrelated_handle_and_clean_exit(self):
        with self._recipe(_SIMPLE) as (home, recipe):
            read_fd, write_fd = os.pipe()
            try:
                os.set_inheritable(write_fd, True)
                session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
                try:
                    self.assertTrue(session.is_ready)
                    self.assertNotEqual(session.exact_pid, os.getpid())
                    os.close(write_fd)
                    write_fd = None
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        try:
                            self.assertEqual(pool.submit(os.read, read_fd, 1).result(2), b"")
                        except TimeoutError:
                            session.terminate()
                            raise
                    result = session.execute(
                        semantic_input=_semantic_input(), host_callbacks=object()
                    )
                    self.assertEqual(result.text_outputs, ("completed",))
                    self.assertIsNone(session.clean_termination_evidence)
                    session.close()
                    proof = session.clean_termination_evidence
                    self.assertEqual(proof.exact_pid, session.exact_pid)
                    self.assertEqual(proof.worker_generation_id, session.worker_generation_id)
                    self.assertEqual(proof.exit_code, 0)
                    self.assertTrue(session.termination_evidence.normal_exit)
                    self.assertFalse(session.termination_evidence.forced_termination)
                finally:
                    with suppress(AgentRunSequentialWorkerUnavailableError):
                        session.terminate()
            finally:
                os.close(read_fd)
                if write_fd is not None:
                    os.close(write_fd)

    def test_missing_handler_is_refused_and_the_exact_child_is_reaped(self):
        with self._recipe("value = 1\n") as (home, recipe):
            with self.assertRaises(AgentRunSequentialWorkerLaunchFailedError) as caught:
                launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            facts = caught.exception.cleanup_evidence
            self.assertTrue(facts.process_started)
            self.assertTrue(facts.cleanup_reaped)
            self.assertGreater(facts.exact_pid, 0)
            self.assertEqual(facts.exit_status, 71)
            self.assertFalse(facts.forced_termination)
            self.assertFalse(facts.normal_exit)

    def test_loss_of_the_parent_channel_ends_the_exact_worker(self):
        with self._recipe(_SIMPLE) as (home, recipe):
            session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            session._liveness.close()
            self.assertEqual(session._process.wait(timeout=3), 72)
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()
            self.assertEqual(session.termination_evidence.exact_pid, session.exact_pid)
            self.assertEqual(session.termination_evidence.exit_status, 72)
            self.assertIsNone(session.clean_termination_evidence)

    def test_final_result_cannot_authorize_success_for_a_hung_worker(self):
        source = """import threading
def handle(request, context):
    threading.Thread(target=threading.Event().wait, daemon=False).start()
    return {"schema_version": 1, "output": [{"type": "text", "text": "pending"}]}
"""
        with self._recipe(source) as (home, recipe):
            session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            result = session.execute(semantic_input=_semantic_input(), host_callbacks=object())
            self.assertEqual(result.text_outputs, ("pending",))
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()
            self.assertIsNone(session.clean_termination_evidence)
            self.assertEqual(session.termination_evidence.exact_pid, session.exact_pid)
            self.assertFalse(session.termination_evidence.normal_exit)
            self.assertTrue(session.termination_evidence.forced_termination)
