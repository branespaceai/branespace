from __future__ import annotations

import ast
import base64
import hashlib
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import Mock, call, patch

from branespace.app.runtime import computer_execution_terminal as terminal_module
from tests.support.http.raw_stall_server import RawHTTPStallServer
from tests.unit.release.test_four_role_acceptance import (
    _git,
    _git_repository,
    _minimal_config,
)
from tools.four_role_acceptance_support import base as live_base
from tools.four_role_acceptance_support import cli as live_cli
from tools.four_role_acceptance_support.base import (
    SEED_MOVE_TYPES,
    WORKFLOW_MOVE_TYPES,
    ContentMarkers,
    FourRoleAcceptanceError,
    RepositoryPin,
    RunIdentity,
    http_json,
    open_sqlite_read_only,
    run_process,
    subprocess_env,
)
from tools.four_role_acceptance_support.catalog import (
    private_ollama_client_environment,
    verify_repository_pin,
)
from tools.four_role_acceptance_support.cli import (
    _ollama_acceptance_connection_settings,
    assert_inspection_payload,
    assert_successful_sequential_result,
)
from tools.four_role_acceptance_support.evidence import (
    assert_core_lifecycle_rows,
    assert_memory_scope_empty,
    assert_private_content_boundary,
)
from tools.release_foundation import process as foundation_process
from tools.release_foundation.errors import ReleaseValidationError

PROJECT_ROOT = Path(__file__).resolve().parents[3]


@contextmanager
def _static_http_response(response: bytes):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(2)
    port = int(listener.getsockname()[1])
    errors: list[BaseException] = []

    def serve() -> None:
        try:
            connection, _address = listener.accept()
            with connection:
                request = bytearray()
                while b"\r\n\r\n" not in request:
                    chunk = connection.recv(64 * 1024)
                    if not chunk:
                        raise AssertionError("test HTTP request was incomplete")
                    request.extend(chunk)
                headers, body = bytes(request).split(b"\r\n\r\n", 1)
                length = 0
                for line in headers.split(b"\r\n")[1:]:
                    name, separator, value = line.partition(b":")
                    if separator and name.lower() == b"content-length":
                        length = int(value.strip())
                while len(body) < length:
                    body += connection.recv(length - len(body))
                connection.sendall(response)
        except BaseException as exc:
            errors.append(exc)
        finally:
            listener.close()

    thread = threading.Thread(target=serve, name="four-role-static-http", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/probe"
    finally:
        thread.join(timeout=3)
        if thread.is_alive():
            raise AssertionError("test HTTP server did not terminate")
        if errors:
            raise AssertionError("test HTTP server failed") from errors[0]


class FourRoleRuntimeEvidenceTests(unittest.TestCase):
    def _assert_hidden_packet_waits_for_delayed_no_echo_pty_readiness(self) -> None:
        marker = live_cli._SEQUENTIAL_PACKET_INPUT_READY
        self.assertEqual(
            marker + b"\n",
            terminal_module._SEQUENTIAL_RUN_CHALLENGE_INPUT_READY,
        )
        approval = b"run 0123456789abcdef"
        packet = b'{"fixture":true}'
        source = f"""
import os
import sys
import termios
import time

descriptor = sys.stdin.fileno()
time.sleep(0.35)
original = termios.tcgetattr(descriptor)
hidden = list(original)
hidden[6] = list(original[6])
hidden[3] &= ~({live_cli._PTY_HIDDEN_LOCAL_FLAGS})
hidden[6][termios.VMIN] = 1
hidden[6][termios.VTIME] = 0
termios.tcsetattr(descriptor, termios.TCSAFLUSH, hidden)
if termios.tcgetattr(descriptor) != hidden:
    raise SystemExit(2)
sys.stdout.buffer.write({marker!r} + b"\\n")
sys.stdout.buffer.flush()
termios.tcdrain(descriptor)
packet = bytearray()
while not packet.endswith(b"\\n"):
    packet.extend(os.read(descriptor, 4096))
termios.tcsetattr(descriptor, termios.TCSAFLUSH, original)
sys.stdout.buffer.write(b'approval_phrase = "{approval.decode("ascii")}"\\n')
sys.stdout.buffer.flush()
if bytes(packet) != {packet!r} + b"\\n":
    raise SystemExit(3)
if sys.stdin.buffer.readline() != {approval!r} + b"\\n":
    raise SystemExit(4)
sys.stdout.write('{{"schema_id":"fixture.hidden_packet.v1","state":"passed"}}\\n')
sys.stdout.flush()
"""
        real_extract = live_cli.extract_schema_payload

        def content_safe_extract(transcript, *, schema_id):
            self.assertNotIn(packet, bytes(transcript))
            return real_extract(transcript, schema_id=schema_id)

        with (
            patch.object(live_cli, "PTY_TIMEOUT_SECONDS", 3.0),
            patch.object(live_cli, "extract_schema_payload", side_effect=content_safe_extract),
        ):
            payload = live_cli.run_pty_dialog(
                command=(sys.executable, "-I", "-S", "-B", "-c", source),
                cwd=PROJECT_ROOT,
                goal=None,
                hidden_packet={"fixture": True},
                expected_schema_id="fixture.hidden_packet.v1",
            )
        self.assertEqual(payload, {"schema_id": "fixture.hidden_packet.v1", "state": "passed"})
        for output in (b"not-ready\n", (marker + b"\n") * 2):
            with (
                self.subTest(output=output),
                patch.object(live_cli, "pty_write") as packet_write,
                self.assertRaises(FourRoleAcceptanceError),
            ):
                live_cli.run_pty_dialog(
                    command=(
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        "-c",
                        f"import os;os.write(1,{output!r})",
                    ),
                    cwd=PROJECT_ROOT,
                    goal=None,
                    hidden_packet={"fixture": True},
                    expected_schema_id="fixture.hidden_packet.v1",
                )
            packet_write.assert_not_called()

    def test_live_memory_seed_is_a_stable_user_fact(self) -> None:
        computer_cwd = Path("/private/tmp/computer")
        markers = ContentMarkers.create(computer_cwd=computer_cwd)

        self.assertRegex(markers.marker, r"\ACobalt Finch [0-9a-f]{16}\Z")
        self.assertEqual(
            markers.fact,
            f"My preferred form of address is {markers.marker}.",
        )
        self.assertEqual(
            markers.seed_goal,
            f"{markers.fact} Please use it in future sessions until I tell you otherwise.",
        )
        self.assertIn("preferred form of address", markers.first_computer_prompt)
        expected_model_computer_request = live_base.canonical_json(
            {
                "schema_id": "agentic_engine.strategy.model_computer_request.v1",
                "schema_version": 1,
                "request": {
                    "schema_version": 1,
                    "executable": "/usr/bin/printf",
                    "arguments": ["%s", "THE_EXACT_RECALLED_FORM_OF_ADDRESS"],
                    "cwd": str(computer_cwd),
                },
            }
        )
        self.assertTrue(
            markers.first_computer_prompt.endswith(f"Markdown:\n{expected_model_computer_request}")
        )
        self.assertEqual(
            markers.first_computer_prompt.count("THE_EXACT_RECALLED_FORM_OF_ADDRESS"),
            1,
        )
        self.assertIn("future sessions", markers.seed_goal)
        for release_fixture_term in (
            "BRANESPACE_RC",
            "release",
            "verification",
            "candidate",
            "Reply ACK",
        ):
            self.assertNotIn(release_fixture_term, markers.seed_goal)

    def test_live_ollama_acceptance_uses_deterministic_temperature(self) -> None:
        self.assertEqual(
            _ollama_acceptance_connection_settings("http://127.0.0.1:11434"),
            {"base_url": "http://127.0.0.1:11434", "temperature": 0.0},
        )

    def test_live_recall_proves_exact_decoded_terminal_computer_stdout(self) -> None:
        marker = "Cobalt Finch 0123456789abcdef"
        terminal_response = {
            "schema_id": "agent.run.sequential.computer_callback_result.v1",
            "schema_version": 1,
            "allowance_ordinal": 2,
            "allowance_remaining": 0,
            "delegation_state": "exhausted",
            "response": {
                "schema_version": 1,
                "outcome": "completed",
                "termination": {"kind": "exit_code", "code": 0},
                "stdout": {
                    "data_base64": base64.b64encode(marker.encode()).decode("ascii"),
                    "byte_count": len(marker.encode()),
                    "complete": True,
                },
                "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
            },
        }
        job_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        payload = {
            "schema_id": "agent.run.sequential.command_result.v1",
            "schema_version": 1,
            "state": "succeeded",
            "lifecycle_present": True,
            "reason_code": None,
            "observation_lane_state": "succeeded",
            "job_id": job_id,
            "run_id": run_id,
            "response": {
                "job_id": job_id,
                "run_id": run_id,
                "move_count": len(WORKFLOW_MOVE_TYPES),
                "output": [
                    {
                        "type": "text",
                        "text": live_base.canonical_json(terminal_response),
                    }
                ],
            },
        }

        identity = assert_successful_sequential_result(
            payload,
            expected_move_types=WORKFLOW_MOVE_TYPES,
            expected_marker=marker,
        )
        self.assertEqual(identity.job_id, job_id)

        terminal_response["response"]["stdout"] = {  # type: ignore[index]
            "data_base64": base64.b64encode(f"{marker}x".encode()).decode("ascii"),
            "byte_count": len(f"{marker}x".encode()),
            "complete": True,
        }
        payload["response"]["output"] = [  # type: ignore[index]
            {"type": "text", "text": live_base.canonical_json(terminal_response)}
        ]
        with self.assertRaisesRegex(FourRoleAcceptanceError, "did not reproduce"):
            assert_successful_sequential_result(
                payload,
                expected_move_types=WORKFLOW_MOVE_TYPES,
                expected_marker=marker,
            )

    def test_process_capture_preserves_bounded_nonzero_stdout_and_stderr(self) -> None:
        completed = run_process(
            (
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.stdout.write('out');sys.stderr.write('err');sys.exit(17)",
            ),
            cwd=PROJECT_ROOT,
            label="bounded nonzero probe",
            expected_returncodes=(17,),
        )

        self.assertEqual(completed.returncode, 17)
        self.assertEqual(completed.stdout, "out")
        self.assertEqual(completed.stderr, "err")

    def test_process_capture_rejects_each_output_stream_overflow_content_safely(
        self,
    ) -> None:
        marker = "PRIVATE_STREAM_MARKER"
        for stream in ("stdout", "stderr"):
            with (
                self.subTest(stream=stream),
                patch.object(live_base, "MAX_CAPTURE_BYTES", 64),
            ):
                code = f"import sys;sys.{stream}.write({marker!r} * 65);sys.{stream}.flush()"
                with self.assertRaises(FourRoleAcceptanceError) as raised:
                    run_process(
                        (sys.executable, "-I", "-B", "-c", code),
                        cwd=PROJECT_ROOT,
                        label="bounded stream probe",
                    )
                self.assertNotIn(marker, str(raised.exception))

    def test_process_acquisition_timeout_cleans_a_late_child(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        cleaned = threading.Event()

        class LateProcess:
            pid = 999_991

        def stalled(*args: object, **kwargs: object) -> LateProcess:
            del args, kwargs
            entered.set()
            release.wait(2)
            return LateProcess()

        with (
            patch.object(foundation_process.subprocess, "Popen", side_effect=stalled),
            patch.object(
                foundation_process,
                "_terminate_process_group",
                side_effect=lambda *args, **kwargs: cleaned.set(),
            ),
            patch.object(live_base, "COMMAND_TIMEOUT_SECONDS", 0.05),
        ):
            with self.assertRaisesRegex(FourRoleAcceptanceError, "could not complete"):
                run_process(("/qualified/program",), cwd=PROJECT_ROOT, label="late spawn")
            self.assertTrue(entered.is_set())
            release.set()
            self.assertTrue(cleaned.wait(2))

    def test_process_capture_kills_and_reaps_inherited_pipe_descendants(self) -> None:
        code = (
            "import os,subprocess,sys;"
            "subprocess.Popen([sys.executable,'-I','-B','-c',"
            "'import time;time.sleep(60)']);"
            "os._exit(0)"
        )
        started = time.monotonic()
        with self.assertRaisesRegex(FourRoleAcceptanceError, "could not complete"):
            run_process(
                (sys.executable, "-I", "-B", "-c", code),
                cwd=PROJECT_ROOT,
                label="descendant custody probe",
            )
        self.assertLess(time.monotonic() - started, 5)

        process = Mock(pid=991_337)
        with (
            patch.object(
                foundation_process.os,
                "killpg",
                side_effect=PermissionError("foreign group"),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "custody was lost"),
        ):
            foundation_process._process_group_exists(process.pid, label="strict probe")
        with (
            patch.object(
                foundation_process.os,
                "killpg",
                side_effect=PermissionError("foreign group"),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "custody was lost"),
        ):
            foundation_process._terminate_process_group(
                process,
                leader_reaped=True,
                label="strict kill",
            )

        completed = Mock(pid=991_339)
        completed.wait.return_value = 0
        with (
            patch.object(foundation_process.sys, "platform", "darwin"),
            patch.object(
                foundation_process,
                "_acquire_process",
                return_value=completed,
            ),
            patch.object(
                foundation_process.os,
                "killpg",
                side_effect=(None, None, PermissionError("recycled group")),
            ) as recycled,
            self.assertRaisesRegex(ReleaseValidationError, "left a descendant process"),
        ):
            foundation_process.run_process_no_output(
                ("/qualified/program",),
                cwd=PROJECT_ROOT,
                environment={},
                timeout_seconds=1,
                label="recycled coordinate",
            )
        self.assertEqual(
            recycled.call_args_list,
            [
                call(completed.pid, 0),
                call(completed.pid, signal.SIGKILL),
                call(completed.pid, 0),
            ],
        )

        with (
            patch.object(foundation_process.sys, "platform", "linux"),
            patch.object(
                foundation_process.os,
                "killpg",
                side_effect=(None, PermissionError("foreign original group")),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "custody was lost"),
        ):
            foundation_process._terminate_process_group(
                process,
                leader_reaped=True,
                label="portable strict drain",
            )

        with (
            patch.object(foundation_process.os, "killpg", return_value=None),
            patch.object(foundation_process, "PROCESS_REAP_SECONDS", 0),
            self.assertRaisesRegex(ReleaseValidationError, "did not drain"),
        ):
            foundation_process._terminate_process_group(
                process,
                leader_reaped=True,
                label="same-user recycled coordinate",
            )

        unreaped = Mock(pid=991_338)
        with patch.object(
            foundation_process.os,
            "killpg",
            side_effect=ProcessLookupError("group already absent"),
        ) as absent:
            foundation_process._terminate_process_group(
                unreaped,
                leader_reaped=False,
                label="already absent coordinate",
            )
        absent.assert_called_once_with(unreaped.pid, signal.SIGKILL)
        unreaped.wait.assert_called_once_with(timeout=foundation_process.PROCESS_REAP_SECONDS)

    def test_subprocess_environment_disables_local_git_fsmonitor_and_hooks(
        self,
    ) -> None:
        environment = subprocess_env()
        count = int(environment["GIT_CONFIG_COUNT"])
        settings = {
            environment[f"GIT_CONFIG_KEY_{index}"]: environment[f"GIT_CONFIG_VALUE_{index}"]
            for index in range(count)
        }

        self.assertEqual(environment["PATH"], "/usr/bin:/bin")
        self.assertEqual(environment["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertEqual(settings["core.fsmonitor"], "false")
        self.assertEqual(settings["core.hooksPath"], "/dev/null")

    def test_ollama_client_receives_a_private_home_outside_source_checkouts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            core = root / "core"
            workspace = root / "workspace"
            core.mkdir()
            workspace.mkdir()
            config = _minimal_config(core=core, workspace=workspace)

            self.assertNotIn("HOME", subprocess_env())
            with private_ollama_client_environment(config) as environment:
                completed = run_process(
                    (
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        "import os;print(os.environ['HOME'])",
                    ),
                    cwd=core,
                    label="private Ollama HOME probe",
                    environment=environment,
                )
                home = Path(completed.stdout.strip())
                self.assertEqual(home, workspace / "ollama-client-home")
                self.assertEqual(home.stat().st_mode & 0o777, 0o700)
                self.assertFalse(home.is_relative_to(core))
            self.assertEqual(tuple(core.iterdir()), ())

    def test_http_transport_preserves_non_success_status_body_and_headers(self) -> None:
        body = b'{"error":"denied"}'
        response = (
            b"HTTP/1.1 409 Conflict\r\n"
            b"Content-Type: application/json\r\n"
            b"Cache-Control: no-store\r\n"
            + f"Content-Length: {len(body)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + body
        )
        with _static_http_response(response) as url:
            result = http_json(
                "POST",
                url,
                body={"value": "fixture"},
                headers={"Authorization": "Bearer acceptance-fixture"},
                timeout=2,
            )

        self.assertEqual(result.status, 409)
        self.assertEqual(result.body, {"error": "denied"})
        self.assertEqual(result.headers["cache-control"], "no-store")

    def test_http_transport_rejects_non_numeric_or_credentialed_authorities(
        self,
    ) -> None:
        for url in (
            "http://localhost:8765/probe",
            "http://user:secret@127.0.0.1:8765/probe",
            "https://127.0.0.1:8765/probe",
        ):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(
                    FourRoleAcceptanceError, "local HTTP request failed"
                ) as raised,
            ):
                http_json("GET", url, timeout=1)
            self.assertNotIn("secret", str(raised.exception))

    def test_http_transport_enforces_one_deadline_and_reaps_slow_peers(self) -> None:
        real_popen = foundation_process.subprocess.Popen
        for scenario in ("slow_headers", "slow_body"):
            processes: list[subprocess.Popen[bytes]] = []

            def launch(
                *args: object,
                _processes: list[subprocess.Popen[bytes]] = processes,
                **kwargs: object,
            ) -> subprocess.Popen[bytes]:
                process = real_popen(*args, **kwargs)
                _processes.append(process)
                return process

            server = RawHTTPStallServer(scenario)
            with (
                self.subTest(scenario=scenario),
                server,
                patch.object(foundation_process.subprocess, "Popen", side_effect=launch),
            ):
                started = time.monotonic()
                with self.assertRaisesRegex(FourRoleAcceptanceError, "local HTTP request failed"):
                    http_json("GET", server.url("/probe"), timeout=0.4)  # type: ignore[arg-type]
                self.assertLess(time.monotonic() - started, 1.5)
                self.assertTrue(server.wait_for_request())
                self.assertTrue(server.wait_for_peer_disconnect())
                self.assertEqual(len(processes), 1)
                self.assertIsNotNone(processes[0].poll())
            server.assert_clean()

    def test_every_live_python_child_is_isolated_and_disables_bytecode(self) -> None:
        self._assert_hidden_packet_waits_for_delayed_no_echo_pty_readiness()
        support = PROJECT_ROOT / "tools/four_role_acceptance_support"
        commands = []
        for path in sorted(support.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.List)
                    and node.elts
                    and ast.unparse(node.elts[0]) == "str(config.python)"
                ):
                    commands.append((path.name, node.lineno, node.elts))
        self.assertGreaterEqual(len(commands), 7)
        for filename, line, elements in commands:
            flags = tuple(ast.unparse(element) for element in elements[1:4])
            self.assertIn("'-I'", flags, f"{filename}:{line}")
            self.assertIn("'-B'", flags, f"{filename}:{line}")

    def test_read_only_sqlite_context_closes_its_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "fixture.sqlite3"
            with closing(sqlite3.connect(database)) as writer:
                writer.execute("CREATE TABLE fixture (value TEXT)")
            with open_sqlite_read_only(database) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM fixture").fetchone(), (0,)
                )
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    def test_direct_help_does_not_dirty_a_clean_runtime_tree_with_bytecode(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "runtime"
            (root / "tools").mkdir(parents=True)
            shutil.copy2(
                PROJECT_ROOT / "tools/four_role_acceptance.py",
                root / "tools/four_role_acceptance.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/compatibility_lock.py",
                root / "tools/compatibility_lock.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/_compatibility_lock_procedures.py",
                root / "tools/_compatibility_lock_procedures.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/compatibility_bundle_inventory.py",
                root / "tools/compatibility_bundle_inventory.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/compatibility_primitives.py",
                root / "tools/compatibility_primitives.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/compatibility_bundle_inventory.py",
                root / "tools/compatibility_bundle_inventory.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "tools/repository_paths.py",
                root / "tools/repository_paths.py",
            )
            shutil.copytree(
                PROJECT_ROOT / "tools/release_foundation",
                root / "tools/release_foundation",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            (root / "tools/release_support").mkdir()
            for name in ("__init__.py", "identity.py"):
                shutil.copy2(
                    PROJECT_ROOT / f"tools/release_support/{name}",
                    root / f"tools/release_support/{name}",
                )
            (root / "branespace/release_identity").mkdir(parents=True)
            shutil.copy2(PROJECT_ROOT / "pyproject.toml", root / "pyproject.toml")
            shutil.copy2(
                PROJECT_ROOT / "VISION.md",
                root / "VISION.md",
            )
            shutil.copy2(
                PROJECT_ROOT / "branespace/__init__.py",
                root / "branespace/__init__.py",
            )
            shutil.copy2(
                PROJECT_ROOT / "branespace/release_identity/__init__.py",
                root / "branespace/release_identity/__init__.py",
            )
            shutil.copytree(
                PROJECT_ROOT / "tools/four_role_acceptance_support",
                root / "tools/four_role_acceptance_support",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

            completed = subprocess.run(
                [sys.executable, str(root / "tools/four_role_acceptance.py"), "--help"],
                cwd=Path(temporary),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertFalse(any(root.rglob("__pycache__")))
            self.assertFalse(any(root.rglob("*.pyc")))

    def test_repository_pin_rejects_ignored_worktree_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, _ = _git_repository(Path(temporary) / "repository")
            (repository / ".gitignore").write_text(".idea/\n", encoding="utf-8")
            _git(repository, "add", ".gitignore")
            _git(repository, "commit", "--quiet", "-m", "ignore fixture")
            commit = _git(repository, "rev-parse", "HEAD")
            idea = repository / ".idea/workspace.xml"
            idea.parent.mkdir()
            idea.write_text("ignored state", encoding="utf-8")
            pin = _minimal_config(core=repository, workspace=Path(temporary)).core
            pin = type(pin)(pin.role, pin.repository, commit)

            with self.assertRaisesRegex(Exception, "not exactly clean"):
                verify_repository_pin(pin)

    def test_repository_pin_rejects_assume_unchanged_byte_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, commit = _git_repository(Path(temporary) / "repository")
            _git(repository, "update-index", "--assume-unchanged", "tracked.txt")
            (repository / "tracked.txt").write_text("hidden drift\n", encoding="utf-8")

            with self.assertRaisesRegex(Exception, "not exactly clean"):
                verify_repository_pin(RepositoryPin("fixture", repository, commit))

    def test_repository_pin_rejects_skip_worktree_byte_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, commit = _git_repository(Path(temporary) / "repository")
            _git(repository, "update-index", "--skip-worktree", "tracked.txt")
            (repository / "tracked.txt").write_text("hidden drift\n", encoding="utf-8")

            with self.assertRaisesRegex(Exception, "not exactly clean"):
                verify_repository_pin(RepositoryPin("fixture", repository, commit))

    def test_repository_pin_ignores_replace_refs_and_requires_raw_commit_bytes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, original = _git_repository(Path(temporary) / "repository")
            (repository / "tracked.txt").write_text("replacement tree\n", encoding="utf-8")
            _git(repository, "add", "tracked.txt")
            _git(repository, "commit", "--quiet", "-m", "replacement")
            replacement = _git(repository, "rev-parse", "HEAD")
            _git(repository, "replace", original, replacement)
            _git(repository, "checkout", "--quiet", "--detach", original)
            self.assertEqual(
                (repository / "tracked.txt").read_text(encoding="utf-8"),
                "replacement tree\n",
            )

            with self.assertRaisesRegex(Exception, "not exactly clean"):
                verify_repository_pin(RepositoryPin("fixture", repository, original))

    def test_public_inspection_requires_exact_four_role_move_order(self) -> None:
        job_id = str(uuid.uuid4())
        payload = {
            "schema_id": "agent.run.sequential.inspection.v1",
            "classification": "completed",
            "reason_code": None,
            "record": {
                "job_id": job_id,
                "move_count": 4,
                "move_page": {
                    "observed_total": 4,
                    "items": [
                        {"move_type": move_type, "state": "completed"}
                        for move_type in WORKFLOW_MOVE_TYPES
                    ],
                },
            },
        }

        assert_inspection_payload(
            payload,
            expected_job_id=job_id,
            expected_move_types=WORKFLOW_MOVE_TYPES,
        )
        payload["record"]["move_page"]["items"][1]["move_type"] = (  # type: ignore[index]
            "agent.run.model_inference.v1"
        )
        with self.assertRaisesRegex(Exception, "not coherent"):
            assert_inspection_payload(
                payload,
                expected_job_id=job_id,
                expected_move_types=WORKFLOW_MOVE_TYPES,
            )

    def test_durable_lifecycle_requires_exact_moves_and_terminal_computer_rows(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            config = _minimal_config(core=workspace, workspace=workspace)
            database = config.home / "data/branespace.sqlite3"
            database.parent.mkdir(parents=True)
            seed = RunIdentity(str(uuid.uuid4()), str(uuid.uuid4()), SEED_MOVE_TYPES)
            workflow = RunIdentity(
                str(uuid.uuid4()),
                str(uuid.uuid4()),
                WORKFLOW_MOVE_TYPES,
            )
            revectorization_job_id = str(uuid.uuid4())
            with closing(sqlite3.connect(database)) as connection, connection:
                _create_lifecycle_schema(connection)
                for identity in (seed, workflow):
                    connection.execute(
                        "INSERT INTO jobs VALUES (?, 'agent.run.v1', 'completed')",
                        (identity.job_id,),
                    )
                    connection.execute(
                        "INSERT INTO runs VALUES (?, ?, 'completed')",
                        (identity.run_id, identity.job_id),
                    )
                    for sequence, move_type in enumerate(identity.move_types, start=1):
                        connection.execute(
                            "INSERT INTO moves VALUES (?, ?, ?, 'completed')",
                            (identity.run_id, sequence, move_type),
                        )
                    for sequence in (2, 4) if identity is workflow else ():
                        connection.execute(
                            """
                            INSERT INTO agent_run_sequential_computer_operations
                            VALUES (?, ?, ?, 'terminal_recorded', 'completed')
                            """,
                            (identity.job_id, identity.run_id, sequence),
                        )
                connection.execute(
                    "INSERT INTO jobs VALUES (?, 'memory.revectorize.v1', 'completed')",
                    (revectorization_job_id,),
                )

            assert_core_lifecycle_rows(
                config,
                identities=(seed, workflow),
                revectorization_job_id=revectorization_job_id,
            )
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute(
                    """
                    UPDATE agent_run_sequential_computer_operations
                    SET state = 'intent_recorded', provider_outcome = NULL
                    WHERE run_id = ? AND move_sequence = 4
                    """,
                    (workflow.run_id,),
                )
            with self.assertRaisesRegex(Exception, "lifecycle rows"):
                assert_core_lifecycle_rows(
                    config,
                    identities=(seed, workflow),
                    revectorization_job_id=revectorization_job_id,
                )

    def test_empty_scope_and_idempotency_custody_are_proved_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            config = _minimal_config(core=workspace, workspace=workspace)
            memory = config.home / ("data/plugins/ai.branespace.memory.local_vector/plugin.sqlite3")
            memory.parent.mkdir(parents=True)
            with closing(sqlite3.connect(memory)) as connection, connection:
                for table in (
                    "memory_generations",
                    "memory_revisions",
                    "memory_vectors",
                    "memory_revectorizations",
                ):
                    connection.execute(f"CREATE TABLE {table} (memory_scope_id TEXT)")
            assert_memory_scope_empty(config)

            core = config.home / "data/branespace.sqlite3"
            core.parent.mkdir(parents=True, exist_ok=True)
            key = "four-role-idempotency-custody"
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute(
                    """
                    CREATE TABLE command_idempotency (
                        command_name TEXT,
                        command_origin TEXT,
                        profile_namespace TEXT,
                        state TEXT,
                        idempotency_key TEXT
                    )
                    """
                )
                connection.execute("CREATE TABLE event_projection (payload TEXT)")
                connection.execute(
                    "INSERT INTO command_idempotency VALUES (?, ?, ?, ?, ?)",
                    (
                        "kernel.agent_runs.invoke",
                        "local.http",
                        "agent.run.sequential.trusted_host.v1",
                        "completed",
                        key,
                    ),
                )
            secret = "BRANESPACE_RC_PRIVATE_CUSTODY_FIXTURE"
            assert_private_content_boundary(
                config,
                private_values=(secret,),
                http_idempotency_key=key,
            )

            leak = config.home / "digest-leak.bin"
            leak.write_text(hashlib.sha256(secret.encode()).hexdigest(), encoding="ascii")
            with self.assertRaisesRegex(Exception, "Private Memory content escaped"):
                assert_private_content_boundary(
                    config,
                    private_values=(secret,),
                    http_idempotency_key=key,
                )
            leak.unlink()
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute("INSERT INTO event_projection VALUES (?)", (key,))
            with self.assertRaisesRegex(Exception, "bounded registry"):
                assert_private_content_boundary(
                    config,
                    private_values=(secret,),
                    http_idempotency_key=key,
                )


def _create_lifecycle_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE jobs (id TEXT, job_type TEXT, state TEXT);
        CREATE TABLE runs (id TEXT, job_id TEXT, state TEXT);
        CREATE TABLE moves (run_id TEXT, sequence INTEGER, move_type TEXT, state TEXT);
        CREATE TABLE agent_run_sequential_computer_operations (
            job_id TEXT,
            run_id TEXT,
            move_sequence INTEGER,
            state TEXT,
            provider_outcome TEXT
        );
        """
    )


if __name__ == "__main__":
    unittest.main()
