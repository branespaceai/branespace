from __future__ import annotations

import ast
import hashlib
import shutil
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
from unittest.mock import patch

from branespace.app.runtime.computer import execution_terminal as terminal_module
from tests.support.http.raw_stall_server import RawHTTPStallServer
from tests.unit.release.four_role.test_four_role_acceptance import (
    _git,
    _git_repository,
    _minimal_config,
)
from tools.four_role_acceptance_support import base as live_base
from tools.four_role_acceptance_support import cli as live_cli
from tools.four_role_acceptance_support import http_surface
from tools.four_role_acceptance_support.base import (
    SEED_MOVE_TYPES,
    WORKFLOW_MOVE_TYPES,
    ContentMarkers,
    FourRoleAcceptanceError,
    RepositoryPin,
    RunIdentity,
    RunReceipt,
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
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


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
        markers = ContentMarkers.create()

        self.assertRegex(markers.marker, r"\ACobalt Finch [0-9a-f]{16}\Z")
        self.assertEqual(
            markers.fact,
            f"My preferred form of address is {markers.marker}.",
        )
        self.assertEqual(
            markers.seed_goal,
            f"{markers.fact} Please use it in future sessions until I tell you otherwise.",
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

    def test_each_surface_reads_fresh_private_files_linked_by_recall(self) -> None:
        markers = ContentMarkers.create()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = markers.prepare_file_recall(root)
            second = markers.prepare_file_recall(root)
            self.assertNotEqual(first.code, second.code)
            self.assertNotEqual(first.suffix, second.suffix)
            for probe in (first, second):
                directory = next(path for path in root.glob("index-*") if path.name in probe.goal)
                index = directory / f"{markers.marker}.txt"
                target = root / index.read_text()
                self.assertEqual(target.name, f"code-{probe.suffix}.txt")
                self.assertEqual(target.read_text(), probe.code)
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                self.assertEqual(index.stat().st_mode & 0o777, 0o600)
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                for hidden in (markers.marker, probe.suffix, first.code, second.code):
                    self.assertNotIn(hidden, probe.goal)
                self.assertNotIn(probe.code, repr(probe))

    def test_live_ollama_acceptance_uses_deterministic_temperature(self) -> None:
        self.assertEqual(
            _ollama_acceptance_connection_settings("http://127.0.0.1:11434"),
            {"base_url": "http://127.0.0.1:11434", "temperature": 0.0},
        )

    def test_live_recall_requires_one_exact_file_code_and_sufficient_moves(self) -> None:
        code = "c803458cc4dd4e01a3e6ec9d07e4f713"
        job_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
        response = {
            "job_id": job_id,
            "run_id": run_id,
            "move_count": 8,
            "output": [{"type": "text", "text": code}],
        }
        payload = {
            "schema_id": "agent.run.sequential.command_result.v1",
            "schema_version": 1,
            "state": "succeeded",
            "lifecycle_present": True,
            "reason_code": None,
            "observation_lane_state": "succeeded",
            "job_id": job_id,
            "run_id": run_id,
            "response": response,
        }

        def verify():
            return assert_successful_sequential_result(
                payload, expected_move_types=WORKFLOW_MOVE_TYPES, expected_marker=code
            )

        self.assertEqual(verify(), RunReceipt(job_id, run_id, 8))
        response["output"] = [{"type": "text", "text": f"Your verification code is `{code}`."}]
        self.assertEqual(verify(), RunReceipt(job_id, run_id, 8))
        for wrong in ("recalled name", code + "x", "x" + code, code + " or " + "f" * 32):
            response["output"] = [{"type": "text", "text": wrong}]
            with self.assertRaisesRegex(FourRoleAcceptanceError, "did not reproduce"):
                verify()
        response["output"] = [{"type": "text", "text": code}]
        for count in (True, 2, 4, 5):
            response["move_count"] = count
            with self.assertRaises(FourRoleAcceptanceError):
                verify()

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

    def test_process_acquisition_unknown_attempts_one_late_abort(self) -> None:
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
            patch.object(foundation_process.subprocess, "Popen", side_effect=stalled) as popen,
            patch.object(
                foundation_process,
                "_abort_retained_process",
                side_effect=lambda *args, **kwargs: cleaned.set(),
            ) as abort,
            patch.object(live_base, "COMMAND_TIMEOUT_SECONDS", 0.05),
        ):
            with self.assertRaisesRegex(FourRoleAcceptanceError, "could not complete") as raised:
                run_process(("/qualified/program",), cwd=PROJECT_ROOT, label="late spawn")
            self.assertIn("acquisition outcome is unknown", str(raised.exception.__cause__))
            self.assertTrue(entered.is_set())
            release.set()
            self.assertTrue(cleaned.wait(2))
        popen.assert_called_once()
        abort.assert_called_once()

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
        http_surface._require_initial_start_status(live_base.HttpResult(200, {}, {}))
        with self.assertRaisesRegex(FourRoleAcceptanceError, "returned an invalid status"):
            http_surface._require_initial_start_status(live_base.HttpResult(999, {}, {}))
        for body, expected in (
            (result.body, "unreported"),
            ({"state": "outcome_unknown", "detail": "private fixture"}, "outcome_unknown"),
            ({"state": "private fixture"}, "unreported"),
            ({"state": ["private fixture"]}, "unreported"),
        ):
            with (
                self.subTest(expected=expected),
                self.assertRaises(FourRoleAcceptanceError) as caught,
            ):
                http_surface._require_initial_start_status(
                    live_base.HttpResult(409, body, result.headers)
                )
            self.assertEqual(
                str(caught.exception),
                f"HTTP sequential start returned status 409 (state={expected}).",
            )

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
                workers = [child for child in processes if "--worker" in child.args]
                self.assertEqual(len(workers), 1)
                self.assertTrue(all(child.poll() is not None for child in processes))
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
            repository_paths = Path("tools/repository/repository_paths.py")
            (root / repository_paths.parent).mkdir(parents=True)
            shutil.copy2(PROJECT_ROOT / repository_paths, root / repository_paths)
            for package in ("tools/compatibility", "tools/release_foundation"):
                shutil.copytree(
                    PROJECT_ROOT / package,
                    root / package,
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
            (root / "docs/vision").mkdir(parents=True)
            shutil.copy2(
                PROJECT_ROOT / "docs/vision/VISION.md",
                root / "docs/vision/VISION.md",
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
                [
                    sys.executable,
                    str(root / "tools/four_role_acceptance_support/four_role_acceptance.py"),
                    "--help",
                ],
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

    def test_public_inspection_requires_two_completed_reads_between_model_calls(self) -> None:
        job, run = str(uuid.uuid4()), str(uuid.uuid4())
        recall, model, computer, *_ = WORKFLOW_MOVE_TYPES
        roles = (recall, model, model, computer, model, computer, model, model)

        def inspect(moves, *, count=None, state="completed", returned_run=run):
            receipt = RunReceipt(job, run, len(moves) if count is None else count)
            payload = {
                "schema_id": "agent.run.sequential.inspection.v1",
                "classification": "completed",
                "reason_code": None,
                "record": {
                    "job_id": job,
                    "run_id": returned_run,
                    "move_count": len(moves),
                    "move_page": {
                        "observed_total": len(moves),
                        "items": [{"move_type": move, "state": state} for move in moves],
                    },
                },
            }
            return assert_inspection_payload(
                payload, receipt=receipt, expected_move_types=WORKFLOW_MOVE_TYPES
            )

        self.assertEqual(inspect(roles).move_types, roles)
        self.assertEqual(inspect(WORKFLOW_MOVE_TYPES).move_types, WORKFLOW_MOVE_TYPES)
        for invalid in (
            (recall, model),
            roles[:-2],
            roles[1:],
            roles + (computer,),
            (recall, model, computer, computer, model),
            (recall, model, model, model),
        ):
            with self.assertRaisesRegex(FourRoleAcceptanceError, "not coherent"):
                inspect(invalid)
        for kwargs in ({"count": 7}, {"state": "failed"}, {"returned_run": str(uuid.uuid4())}):
            with self.assertRaisesRegex(FourRoleAcceptanceError, "not coherent"):
                inspect(roles, **kwargs)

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
                    for sequence in (3, 5) if identity is workflow else ():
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
                    WHERE run_id = ? AND move_sequence = 5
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
            core = config.home / "data/branespace.sqlite3"
            core.parent.mkdir(parents=True)
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute(
                    "CREATE TABLE memory_corpus_scopes (scope_key TEXT PRIMARY KEY, "
                    "plugin_id TEXT, memory_scope_id TEXT)"
                )
                for table in (
                    "memory_corpus_observations",
                    "memory_corpus_generations",
                    "memory_corpus_vectors",
                    "memory_corpus_rebuilds",
                ):
                    connection.execute(f"CREATE TABLE {table} (scope_key TEXT)")
                connection.execute(
                    "CREATE TABLE memory_corpus_revisions (scope_key TEXT, proposition_text TEXT)"
                )
                connection.execute(
                    "INSERT INTO memory_corpus_scopes VALUES ('own', ?, ?)",
                    (config.memory_plugin_id, config.memory_scope_id),
                )
            assert_memory_scope_empty(config)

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
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute(
                    "INSERT INTO memory_corpus_revisions VALUES ('own', ?)", (secret,)
                )
            with self.assertRaisesRegex(FourRoleAcceptanceError, "not empty"):
                assert_memory_scope_empty(config)
            assert_private_content_boundary(
                config,
                private_values=(secret,),
                retained_values=(secret,),
                http_idempotency_key=key,
            )

            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute(
                    "INSERT INTO memory_corpus_revisions VALUES ('other', ?)", (secret,)
                )
            with self.assertRaisesRegex(FourRoleAcceptanceError, "Private Memory content escaped"):
                assert_private_content_boundary(
                    config,
                    private_values=(secret,),
                    retained_values=(secret,),
                    http_idempotency_key=key,
                )
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute("DELETE FROM memory_corpus_revisions WHERE scope_key = 'other'")
            with self.assertRaisesRegex(FourRoleAcceptanceError, "Private Memory content escaped"):
                assert_private_content_boundary(
                    config, private_values=(secret,), http_idempotency_key=key
                )
            leak = config.home / "digest-leak.bin"
            leak.write_text(hashlib.sha256(secret.encode()).hexdigest(), encoding="ascii")
            with self.assertRaisesRegex(Exception, "Private Memory content escaped"):
                assert_private_content_boundary(
                    config,
                    private_values=(secret,),
                    retained_values=(secret,),
                    http_idempotency_key=key,
                )
            leak.unlink()
            with closing(sqlite3.connect(core)) as connection, connection:
                connection.execute("INSERT INTO event_projection VALUES (?)", (key,))
            with self.assertRaisesRegex(Exception, "bounded registry"):
                assert_private_content_boundary(
                    config,
                    private_values=(secret,),
                    retained_values=(secret,),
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
