from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from tests.support.http.raw_stall_server import RawHTTPStallServer
from tests.unit.release.compatibility import test_compatibility_lock as compatibility_fixtures
from tools.core_release import release
from tools.four_role_acceptance_support.base import (
    INFERENCE_MODEL_DIGEST,
    INFERENCE_MODEL_ID,
    SOURCE_EMBEDDING_MODEL_DIGEST,
    SOURCE_EMBEDDING_MODEL_ID,
    TARGET_EMBEDDING_MODEL_DIGEST,
    TARGET_EMBEDDING_MODEL_ID,
)
from tools.release_foundation.loopback_http import request_loopback_json
from tools.release_foundation.process import (
    run_captured_process_bytes,
    run_captured_process_result,
)
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_lock_creation import git_capture as lock_creation_git
from tools.release_lock_creation import ollama_capture as lock_creation_ollama
from tools.release_lock_creation import orchestration as lock_creation
from tools.release_lock_creation import publication as lock_publication
from tools.release_support import bundle as release_bundle
from tools.release_support.identity import ReleaseValidationError


class _RawResponseServer:
    def __init__(self, response: bytes) -> None:
        self.response = response
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self.base_url = ""

    def __enter__(self) -> _RawResponseServer:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(2)
        except BaseException:
            listener.close()
            raise
        self._listener = listener
        self.base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if self._listener is not None:
            self._listener.close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._error is not None and exc_type is None:
            raise AssertionError("raw response fixture failed") from self._error
        return False

    def _serve(self) -> None:
        try:
            if self._listener is None:
                return
            connection, _address = self._listener.accept()
            with connection:
                request = bytearray()
                while b"\r\n\r\n" not in request:
                    chunk = connection.recv(64 * 1024)
                    if not chunk:
                        return
                    request.extend(chunk)
                connection.sendall(self.response)
        except BaseException as exc:
            self._error = exc


class CompatibilityLockCreationTests(unittest.TestCase):
    def test_provider_snapshot_coordinates_match_both_release_catalog_plugins(self) -> None:
        repositories = {
            "core": lock_creation_git.ExactRepository(
                "core",
                "branespace",
                Path("/core"),
                "a" * 40,
            ),
            "ollama_provider": lock_creation_git.ExactRepository(
                "ollama_provider",
                "provider.ollama",
                Path("/ollama"),
                "b" * 40,
            ),
            "openai_provider": lock_creation_git.ExactRepository(
                "openai_provider",
                "provider.openai",
                Path("/openai"),
                "c" * 40,
            ),
        }
        coordinates = {
            "source_manifest_sha256": "sha256:" + "1" * 64,
            "activated_manifest_digest": "sha256:" + "2" * 64,
            "runtime_artifact_revision": "sha256:" + "3" * 64,
        }
        catalogs = lock_creation_git.CatalogCapture(
            catalogs={},
            plugins={
                "ollama": dict(coordinates),
                "openai": dict(coordinates),
            },
            sidecars={},
        )
        result = Mock()
        result.public_mapping.return_value = coordinates

        with patch.object(
            lock_creation,
            "verify_provider_snapshot_provenance",
            return_value=result,
        ) as verify:
            lock_creation._verify_provider_snapshot_coordinates(
                repositories,
                catalogs=catalogs,
            )

        self.assertEqual(
            [call.kwargs["snapshot"] for call in verify.call_args_list],
            ["provider.ollama", "provider.openai"],
        )
        self.assertEqual(
            [call.kwargs["provider_pin"] for call in verify.call_args_list],
            ["b" * 40, "c" * 40],
        )
        self.assertTrue(
            all(call.kwargs["runtime_pin"] == "a" * 40 for call in verify.call_args_list)
        )

        catalogs.plugins["openai"]["runtime_artifact_revision"] = "sha256:" + "4" * 64
        with (
            patch.object(
                lock_creation,
                "verify_provider_snapshot_provenance",
                return_value=result,
            ),
            self.assertRaisesRegex(ReleaseValidationError, "snapshot provenance differs"),
        ):
            lock_creation._verify_provider_snapshot_coordinates(
                repositories,
                catalogs=catalogs,
            )

    def test_catalog_workspaces_resolve_a_noncanonical_temporary_alias(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve(strict=True)
            canonical = root / "canonical"
            canonical.mkdir()
            alias = root / "alias"
            alias.symlink_to(canonical, target_is_directory=True)
            repositories = {
                role: lock_creation_git.ExactRepository(
                    role,
                    role,
                    root / role,
                    character * 40,
                )
                for role, character in (
                    ("core", "a"),
                    ("ollama_provider", "e"),
                    ("openai_provider", "8"),
                    ("public_text_link_filter", "f"),
                    ("agentic_engine", "b"),
                    ("memory", "c"),
                    ("macos_computer_resource", "d"),
                    ("spatial_local_lexical", "7"),
                )
            }
            with (
                patch.object(
                    lock_creation.tempfile,
                    "TemporaryDirectory",
                    return_value=nullcontext(str(alias)),
                ),
                patch.object(
                    lock_creation,
                    "_capture_repositories",
                    return_value=repositories,
                ),
                patch.object(lock_creation, "validate_release_inputs"),
                patch.object(
                    lock_creation,
                    "_canonical_artifact_directory",
                    return_value=root / "artifacts",
                ),
                patch.object(
                    lock_creation,
                    "capture_catalogs",
                    side_effect=ReleaseValidationError("stop after catalog capture"),
                ) as capture,
                self.assertRaisesRegex(ReleaseValidationError, "stop after catalog"),
            ):
                self._capture_snapshot(root)
            self.assertEqual(capture.call_args.kwargs["workspace"], canonical)

            with (
                patch.object(
                    release_bundle.tempfile,
                    "TemporaryDirectory",
                    return_value=nullcontext(str(alias)),
                ),
                patch.object(release_bundle, "_verify_dependency_lock_sources"),
                patch.object(release_bundle, "_verify_operator_document_sources"),
                patch.object(release_bundle, "_verify_closeout_audit_source"),
                patch.object(
                    release_bundle,
                    "_stage_catalogs",
                    side_effect=ReleaseValidationError("stop after bundle catalog capture"),
                ) as stage,
                self.assertRaisesRegex(ReleaseValidationError, "stop after bundle catalog"),
            ):
                release_bundle._verify_bundle_sources(
                    root,
                    lock={},
                    repositories={"core": Mock(), "closeout": Mock()},
                )
            self.assertEqual(stage.call_args.args[0], canonical)

    def test_create_lock_runs_both_real_loaders_on_stage_and_final(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "compatibility-lock.json"
            snapshot = lock_creation.LockSnapshot(
                lock=compatibility_fixtures._lock_fixture(),
                currentness_sha256="sha256:" + "1" * 64,
                source_roots=(source,),
                artifact_root=artifacts,
            )
            with patch.object(
                lock_creation,
                "_capture_lock_snapshot",
                side_effect=(snapshot, snapshot),
            ) as capture:
                found = self._create(output)
            self.assertEqual(found, output.parent.resolve() / output.name)
            self.assertEqual(capture.call_count, 2)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            lock_creation._validate_exact_lock_file(
                output,
                expected_bytes=output.read_bytes(),
            )

    def test_create_lock_publishes_canonical_absent_file_from_two_equal_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "compatibility-lock.json"
            snapshot = lock_creation.LockSnapshot(
                lock={"schema_id": "test", "schema_version": 1},
                currentness_sha256="sha256:" + "1" * 64,
                source_roots=(source,),
                artifact_root=artifacts,
            )
            with (
                patch.object(
                    lock_creation,
                    "_capture_lock_snapshot",
                    side_effect=(snapshot, snapshot),
                ) as capture,
                patch.object(lock_creation, "_validate_exact_lock_file") as validate,
            ):
                found = self._create(output)
            self.assertEqual(found, output.parent.resolve() / output.name)
            self.assertEqual(
                output.read_bytes(),
                b'{"schema_id":"test","schema_version":1}',
            )
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertEqual(capture.call_count, 2)
            self.assertEqual(validate.call_count, 3)
            self.assertFalse((root / ".compatibility-lock.json.pending").exists())

    def test_create_lock_rejects_second_snapshot_drift_and_removes_private_stage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            first = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "1" * 64,
                (source,),
                artifacts,
            )
            second = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "2" * 64,
                (source,),
                artifacts,
            )
            output = root / "lock.json"
            with (
                patch.object(
                    lock_creation,
                    "_capture_lock_snapshot",
                    side_effect=(first, second),
                ),
                patch.object(lock_creation, "_validate_exact_lock_file"),
                self.assertRaisesRegex(ReleaseValidationError, "inputs changed"),
            ):
                self._create(output)
            self.assertFalse(output.exists())
            self.assertFalse((root / ".lock.json.pending").exists())

    def test_create_lock_never_replaces_an_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "lock.json"
            output.write_bytes(b"owned\n")
            os.chmod(output, 0o600)
            snapshot = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "1" * 64,
                (source,),
                artifacts,
            )
            with (
                patch.object(lock_creation, "_capture_lock_snapshot", return_value=snapshot),
                self.assertRaisesRegex(ReleaseValidationError, "already exists"),
            ):
                self._create(output)
            self.assertEqual(output.read_bytes(), b"owned\n")

    def test_create_lock_cleans_its_pending_when_atomic_publication_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "lock.json"
            snapshot = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "1" * 64,
                (source,),
                artifacts,
            )
            with (
                patch.object(
                    lock_creation,
                    "_capture_lock_snapshot",
                    side_effect=(snapshot, snapshot),
                ),
                patch.object(lock_creation, "_validate_exact_lock_file"),
                patch.object(
                    lock_publication.LockPublication,
                    "publish_or_recognize",
                    side_effect=ReleaseValidationError("publication failed"),
                ),
                self.assertRaisesRegex(ReleaseValidationError, "publication failed"),
            ):
                self._create(output)
            self.assertFalse(output.exists())
            self.assertFalse((root / ".lock.json.pending").exists())

    def test_create_lock_recognizes_an_exact_private_final_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "lock.json"
            expected = b'{"value":1}'
            output.write_bytes(expected)
            os.chmod(output, 0o600)
            identity = (output.stat().st_dev, output.stat().st_ino)
            snapshot = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "1" * 64,
                (source,),
                artifacts,
            )
            with (
                patch.object(
                    lock_creation,
                    "_capture_lock_snapshot",
                    side_effect=(snapshot, snapshot),
                ) as capture,
                patch.object(lock_creation, "_validate_exact_lock_file") as validate,
            ):
                found = self._create(output)
            self.assertEqual(found, output.parent.resolve() / output.name)
            self.assertEqual(output.read_bytes(), expected)
            self.assertEqual((output.stat().st_dev, output.stat().st_ino), identity)
            self.assertEqual(capture.call_count, 2)
            self.assertEqual(validate.call_count, 3)

    def test_create_lock_replaces_safe_partial_pending_then_publishes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifacts = root / "artifacts"
            source.mkdir()
            artifacts.mkdir()
            output = root / "lock.json"
            pending = root / ".lock.json.pending"
            pending.write_bytes(b"partial")
            os.chmod(pending, 0o600)
            snapshot = lock_creation.LockSnapshot(
                {"value": 1},
                "sha256:" + "1" * 64,
                (source,),
                artifacts,
            )
            with (
                patch.object(
                    lock_creation,
                    "_capture_lock_snapshot",
                    side_effect=(snapshot, snapshot),
                ),
                patch.object(lock_creation, "_validate_exact_lock_file"),
            ):
                self._create(output)
            self.assertEqual(output.read_bytes(), b'{"value":1}')
            self.assertFalse(pending.exists())

    def test_publication_recovers_sigkill_pending_and_linked_cut_points(self) -> None:
        contents = b'{"value":1}'
        for phase in ("partial", "pending", "linked"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary).resolve() / "lock.json"
                encoded = base64.b64encode(contents).decode("ascii")
                script = "\n".join(
                    (
                        "import base64, os, signal, sys",
                        "from pathlib import Path",
                        "from tools.release_lock_creation.publication import LockPublication",
                        "output = Path(sys.argv[1])",
                        "if sys.argv[3] == 'partial':",
                        "    pending = output.with_name('.lock.json.pending')",
                        "    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)",
                        "    os.write(descriptor, b'partial')",
                        "    os.fsync(descriptor)",
                        "    os.close(descriptor)",
                        "    os.kill(os.getpid(), signal.SIGKILL)",
                        "record = LockPublication(output, base64.b64decode(sys.argv[2]))",
                        "record.__enter__()",
                        "if sys.argv[3] == 'linked':",
                        "    os.link(record.pending, record.destination)",
                        "    descriptor = os.open(record.destination.parent, os.O_RDONLY)",
                        "    os.fsync(descriptor)",
                        "    os.close(descriptor)",
                        "os.kill(os.getpid(), signal.SIGKILL)",
                    )
                )
                completed = subprocess.run(
                    (sys.executable, "-B", "-c", script, str(output), encoded, phase),
                    cwd=Path(__file__).resolve().parents[4],
                    env=sanitized_release_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(completed.returncode, -signal.SIGKILL)
                with lock_publication.LockPublication(output, contents) as transaction:
                    self.assertEqual(transaction.validation_path.read_bytes(), contents)
                    transaction.publish_or_recognize()
                self.assertEqual(output.read_bytes(), contents)
                self.assertEqual(output.stat().st_nlink, 1)
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                self.assertFalse((output.parent / ".lock.json.pending").exists())

    def test_publication_preserves_final_after_post_link_failure(self) -> None:
        contents = b'{"value":1}'
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary).resolve() / "lock.json"
            with (
                self.assertRaisesRegex(ReleaseValidationError, "unqualified"),
                lock_publication.LockPublication(output, contents) as transaction,
                patch.object(
                    transaction,
                    "_fsync_parent",
                    side_effect=ReleaseValidationError("injected post-link failure"),
                ),
            ):
                transaction.publish_or_recognize()
            self.assertEqual(output.read_bytes(), contents)
            self.assertEqual(output.stat().st_nlink, 1)
            self.assertFalse((output.parent / ".lock.json.pending").exists())

    def test_publication_rejects_a_competing_creator_without_mutation(self) -> None:
        contents = b'{"value":1}'
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary).resolve() / "lock.json"
            with (
                lock_publication.LockPublication(output, contents),
                self.assertRaisesRegex(ReleaseValidationError, "busy"),
                lock_publication.LockPublication(output, contents),
            ):
                self.fail("a competing publication acquired the parent lock")
            self.assertFalse(output.exists())
            self.assertFalse((output.parent / ".lock.json.pending").exists())

    def test_create_lock_parser_exposes_only_derivable_inputs(self) -> None:
        pin = "a" * 40
        args = release._build_parser().parse_args(
            (
                "create-lock",
                "--runtime-pin",
                pin,
                "--ollama-provider-repository",
                "/external/ollama",
                "--ollama-provider-pin",
                "e" * 40,
                "--openai-provider-repository",
                "/external/openai",
                "--openai-provider-pin",
                "8" * 40,
                "--public-text-link-filter-repository",
                "/external/public-text-link-filter",
                "--public-text-link-filter-pin",
                "f" * 40,
                "--agentic-engine-repository",
                "/external/agentic",
                "--agentic-engine-pin",
                "b" * 40,
                "--memory-repository",
                "/external/memory",
                "--memory-pin",
                "c" * 40,
                "--macos-computer-repository",
                "/external/computer",
                "--macos-computer-pin",
                "d" * 40,
                "--spatial-local-lexical-repository",
                "/external/spatial-local-lexical",
                "--spatial-local-lexical-pin",
                "7" * 40,
                "--artifact-dir",
                "/release/artifacts",
                "--ollama-base-url",
                "http://127.0.0.1:11434",
                "--inference-model",
                INFERENCE_MODEL_ID,
                "--embedding-source-model",
                SOURCE_EMBEDDING_MODEL_ID,
                "--embedding-target-model",
                TARGET_EMBEDDING_MODEL_ID,
                "--output",
                "/release/compatibility-lock.json",
            )
        )
        self.assertEqual(args.command, "create-lock")
        self.assertEqual(args.runtime_pin, pin)
        self.assertFalse(
            {"hash", "host", "version", "scope"} & set(vars(args)),
            vars(args),
        )

    def _create(self, output: Path) -> Path:
        return lock_creation.create_compatibility_lock(
            output,
            runtime_pin="a" * 40,
            ollama_provider_repository=Path("/unused/ollama"),
            ollama_provider_pin="e" * 40,
            openai_provider_repository=Path("/unused/openai"),
            openai_provider_pin="8" * 40,
            public_text_link_filter_repository=Path("/unused/public-text-link-filter"),
            public_text_link_filter_pin="f" * 40,
            agentic_engine_repository=Path("/unused/agentic"),
            agentic_engine_pin="b" * 40,
            memory_repository=Path("/unused/memory"),
            memory_pin="c" * 40,
            macos_computer_repository=Path("/unused/computer"),
            macos_computer_pin="d" * 40,
            spatial_local_lexical_repository=Path("/unused/spatial-local-lexical"),
            spatial_local_lexical_pin="7" * 40,
            artifact_directory=Path("/unused/artifacts"),
            ollama_base_url="http://127.0.0.1:11434",
            inference_model_id=INFERENCE_MODEL_ID,
            embedding_source_model_id=SOURCE_EMBEDDING_MODEL_ID,
            embedding_target_model_id=TARGET_EMBEDDING_MODEL_ID,
        )

    @staticmethod
    def _capture_snapshot(root: Path) -> lock_creation.LockSnapshot:
        return lock_creation._capture_lock_snapshot(
            runtime_pin="a" * 40,
            ollama_provider_repository=root / "ollama",
            ollama_provider_pin="e" * 40,
            openai_provider_repository=root / "openai",
            openai_provider_pin="8" * 40,
            public_text_link_filter_repository=root / "public-text-link-filter",
            public_text_link_filter_pin="f" * 40,
            agentic_engine_repository=root / "agentic",
            agentic_engine_pin="b" * 40,
            memory_repository=root / "memory",
            memory_pin="c" * 40,
            macos_computer_repository=root / "computer",
            macos_computer_pin="d" * 40,
            spatial_local_lexical_repository=root / "spatial-local-lexical",
            spatial_local_lexical_pin="7" * 40,
            artifact_directory=root / "artifacts",
            ollama_base_url="http://127.0.0.1:11434",
            inference_model_id=INFERENCE_MODEL_ID,
            embedding_source_model_id=SOURCE_EMBEDDING_MODEL_ID,
            embedding_target_model_id=TARGET_EMBEDDING_MODEL_ID,
        )


class ReleaseFoundationCustodyTests(unittest.TestCase):
    def test_invalid_argv_with_input_bytes_does_not_leak_a_descriptor(self) -> None:
        before = len(os.listdir("/dev/fd"))
        for _index in range(20):
            with self.assertRaisesRegex(ReleaseValidationError, "arguments"):
                run_captured_process_bytes(
                    (),
                    cwd=Path.cwd().resolve(),
                    environment={},
                    timeout_seconds=1,
                    label="invalid capture",
                    input_bytes=b"private input",
                )
        for invalid_mask in (-1, 0o1000, True):
            with self.assertRaisesRegex(ReleaseValidationError, "bounds"):
                run_captured_process_result(
                    (sys.executable, "-B", "-c", "raise SystemExit(0)"),
                    cwd=Path.cwd().resolve(),
                    environment={"PATH": "/usr/bin:/bin"},
                    timeout_seconds=1,
                    label="invalid result capture",
                    input_bytes=b"private input",
                    child_umask=invalid_mask,
                )
        self.assertEqual(len(os.listdir("/dev/fd")), before)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            os.chmod(root, 0o700)
            created = root / "child-created"
            previous_mask = os.umask(0o077)
            try:
                captured = run_captured_process_result(
                    (
                        sys.executable,
                        "-B",
                        "-c",
                        (
                            "import os,pathlib,sys;"
                            "mask=os.umask(0o077);os.umask(mask);"
                            "pathlib.Path(sys.argv[1]).write_bytes(b'x');"
                            "print(f'{mask:03o}')"
                        ),
                        str(created),
                    ),
                    cwd=root,
                    environment={"PATH": "/usr/bin:/bin"},
                    timeout_seconds=5,
                    label="child umask capture",
                    child_umask=0o022,
                )
                self.assertEqual(os.umask(0o077), 0o077)
            finally:
                os.umask(previous_mask)
            root_mode = root.stat().st_mode & 0o777
            created_mode = created.stat().st_mode & 0o777
        self.assertEqual(captured.returncode, 0)
        self.assertEqual(captured.stdout, b"022\n")
        self.assertEqual(captured.stderr, b"")
        self.assertEqual(root_mode, 0o700)
        self.assertEqual(created_mode, 0o644)

    def test_loopback_transport_accepts_one_strict_closed_json_response(self) -> None:
        response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 2\r\n"
            b"Connection: close\r\n\r\n{}"
        )
        for endpoint in ("/api/ps", "/api/version"):
            with self.subTest(endpoint=endpoint), _RawResponseServer(response) as server:
                captured = request_loopback_json(
                    server.base_url,
                    endpoint,
                    timeout_seconds=2,
                )
            self.assertEqual(captured.value, {})
            self.assertEqual(captured.raw_sha256, self._digest(b"{}"))

    def test_loopback_transport_rejects_wrong_endpoint_body_shapes_before_spawn(self) -> None:
        requests = (
            ("/api/version", {}),
            ("/api/tags", {"unexpected": True}),
            ("/api/show", None),
            ("/api/show", {"model": "qualified", "verbose": True}),
        )
        for endpoint, payload in requests:
            with (
                self.subTest(endpoint=endpoint, payload=payload),
                self.assertRaisesRegex(ReleaseValidationError, "request is invalid"),
            ):
                request_loopback_json(
                    "http://127.0.0.1:11434",
                    endpoint,
                    payload=payload,
                    timeout_seconds=1,
                )

    def test_loopback_transport_rejects_undeclared_trailing_bytes(self) -> None:
        responses = (
            (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: 2\r\n"
                b"Connection: close\r\n\r\n{}X"
            ),
            (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Transfer-Encoding: chunked\r\n"
                b"Connection: close\r\n\r\n"
                b"2\r\n{}\r\n0\r\n\r\nX"
            ),
        )
        for response in responses:
            with (
                self.subTest(response=response),
                _RawResponseServer(response) as server,
                self.assertRaises(ReleaseValidationError),
            ):
                request_loopback_json(
                    server.base_url,
                    "/api/version",
                    timeout_seconds=2,
                )

    def test_loopback_transport_bounds_stalled_headers_and_body_and_reaps(self) -> None:
        for scenario in ("accepted_no_headers", "slow_headers", "slow_body"):
            server = RawHTTPStallServer(scenario)
            started = time.monotonic()
            with server:
                with self.assertRaises(ReleaseValidationError):
                    request_loopback_json(
                        server.url("/").removesuffix("/"),
                        "/api/version",
                        timeout_seconds=0.5,
                    )
                self.assertTrue(server.wait_for_request())
                self.assertTrue(server.wait_for_peer_disconnect())
            self.assertLess(time.monotonic() - started, 2.5)
            server.assert_clean()

    @staticmethod
    def _digest(value: bytes) -> str:
        return "sha256:" + hashlib.sha256(value).hexdigest()


class OllamaLockCaptureTests(unittest.TestCase):
    def test_capture_rejects_nonloopback_before_filesystem_or_network_access(self) -> None:
        with (
            patch.object(lock_creation_ollama, "_capture_client_executable") as executable,
            patch.object(lock_creation_ollama, "_request_json") as request,
            self.assertRaisesRegex(ReleaseValidationError, "exact loopback"),
        ):
            self._capture(base_url="https://example.invalid")
        executable.assert_not_called()
        request.assert_not_called()

    def test_capture_rejects_wrong_schema_fixed_model_before_network_access(self) -> None:
        with (
            patch.object(lock_creation_ollama, "_request_json") as request,
            self.assertRaisesRegex(ReleaseValidationError, "schema-fixed"),
        ):
            self._capture(inference_model_id="wrong:latest")
        request.assert_not_called()

    def test_capture_rejects_ambiguous_selected_model_inventory(self) -> None:
        prefixed = self._inventory(INFERENCE_MODEL_ID, INFERENCE_MODEL_DIGEST)
        prefixed["digest"] = f"sha256:{INFERENCE_MODEL_DIGEST}"
        with self.assertRaisesRegex(ReleaseValidationError, "inventory identity"):
            lock_creation_ollama._model_inventory({"models": [prefixed]})

        wrong = lock_creation_ollama._model_inventory(
            {"models": [self._inventory(INFERENCE_MODEL_ID, "0" * 64)]}
        )
        with (
            patch.object(lock_creation_ollama, "_request_json") as request,
            self.assertRaisesRegex(ReleaseValidationError, "digest is not qualified"),
        ):
            lock_creation_ollama._capture_model(
                "http://127.0.0.1:11434",
                inventory=wrong,
                model_id=INFERENCE_MODEL_ID,
                capability="completion",
                expected_digest=INFERENCE_MODEL_DIGEST,
                dimensions_required=False,
            )
        request.assert_not_called()

        executable = self._executable()
        inventory = {
            "models": [
                {
                    "name": INFERENCE_MODEL_ID,
                    "model": INFERENCE_MODEL_ID,
                    "digest": INFERENCE_MODEL_DIGEST,
                },
                {
                    "name": "qualified-alias:latest",
                    "model": INFERENCE_MODEL_ID,
                    "digest": INFERENCE_MODEL_DIGEST,
                },
            ]
        }
        with (
            patch.object(
                lock_creation_ollama,
                "_capture_client_executable",
                return_value=executable,
            ),
            patch.object(lock_creation_ollama, "_client_version", return_value="0.12.0"),
            patch.object(
                lock_creation_ollama,
                "_request_json",
                side_effect=(
                    ({"version": "0.12.0"}, self._digest(b"version")),
                    (inventory, self._digest(b"tags")),
                ),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "absent or ambiguous"),
        ):
            self._capture()

    def test_capture_derives_fixed_models_capabilities_dimensions_and_client_pin(self) -> None:
        executable = self._executable()
        inventory = {
            "models": [
                self._inventory(INFERENCE_MODEL_ID, INFERENCE_MODEL_DIGEST),
                self._inventory(
                    SOURCE_EMBEDDING_MODEL_ID,
                    SOURCE_EMBEDDING_MODEL_DIGEST,
                ),
                self._inventory(
                    TARGET_EMBEDDING_MODEL_ID,
                    TARGET_EMBEDDING_MODEL_DIGEST,
                ),
            ]
        }
        responses = (
            ({"version": "0.12.0"}, self._digest(b"version")),
            (inventory, self._digest(b"tags")),
            ({"capabilities": ["completion"]}, self._digest(b"inference")),
            (
                {
                    "capabilities": ["embedding"],
                    "model_info": {"qwen3.embedding_length": 2560},
                },
                self._digest(b"source"),
            ),
            (
                {
                    "capabilities": ["embedding"],
                    "model_info": {"qwen3.embedding_length": 1024},
                },
                self._digest(b"target"),
            ),
        )
        with (
            patch.object(
                lock_creation_ollama,
                "_capture_client_executable",
                return_value=executable,
            ) as capture_executable,
            patch.object(lock_creation_ollama, "_client_version", return_value="0.12.0"),
            patch.object(lock_creation_ollama, "_request_json", side_effect=responses),
        ):
            found = self._capture()
        self.assertEqual(capture_executable.call_count, 2)
        self.assertEqual(
            found.ollama["client_executable_sha256"],
            executable.digest,
        )
        self.assertEqual(found.models["embedding_source"]["dimensions"], 2560)
        self.assertEqual(found.models["embedding_target"]["dimensions"], 1024)
        self.assertEqual(
            found.models["inference"]["manifest_sha256"],
            f"sha256:{INFERENCE_MODEL_DIGEST}",
        )

    def test_client_version_uses_a_controlled_private_home_for_its_full_lifetime(self) -> None:
        observed_home: Path | None = None

        def capture(*_args: object, **kwargs: object) -> bytes:
            nonlocal observed_home
            environment = kwargs["environment"]
            self.assertIsInstance(environment, dict)
            observed_home = Path(environment["HOME"])
            self.assertTrue(observed_home.is_dir())
            self.assertEqual(observed_home.stat().st_mode & 0o777, 0o700)
            self.assertEqual(Path(environment["TMPDIR"]).parent, observed_home)
            self.assertNotEqual(environment["HOME"], os.environ.get("HOME"))
            return b"ollama version is 0.32.6\n"

        with patch.object(
            lock_creation_ollama,
            "run_captured_process_bytes",
            side_effect=capture,
        ):
            version = lock_creation_ollama._client_version(lock_creation_ollama.OLLAMA_EXECUTABLE)
        self.assertEqual(version, "0.32.6")
        self.assertIsNotNone(observed_home)
        self.assertFalse(observed_home.exists())

    def _capture(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        inference_model_id: str = INFERENCE_MODEL_ID,
    ) -> lock_creation_ollama.OllamaCapture:
        return lock_creation_ollama.capture_ollama(
            base_url=base_url,
            inference_model_id=inference_model_id,
            embedding_source_model_id=SOURCE_EMBEDDING_MODEL_ID,
            embedding_target_model_id=TARGET_EMBEDDING_MODEL_ID,
        )

    @staticmethod
    def _inventory(model_id: str, digest: str) -> dict[str, object]:
        return {"name": model_id, "model": model_id, "digest": digest}

    @staticmethod
    def _executable() -> lock_creation_ollama._ExecutableCapture:
        return lock_creation_ollama._ExecutableCapture(
            lock_creation_ollama.OLLAMA_EXECUTABLE,
            "sha256:" + "e" * 64,
            (1, 2, 3),
        )

    @staticmethod
    def _digest(value: bytes) -> str:
        return "sha256:" + hashlib.sha256(value).hexdigest()


class LockCatalogDerivationTests(unittest.TestCase):
    def test_public_text_link_filter_coordinate_and_sidecar_are_derived_from_plugin_repo(
        self,
    ) -> None:
        repository = Path(__file__).resolve().parents[4]
        provider_mapping = json.loads(
            (
                repository
                / "tests/fixtures/plugin_catalog/provider.public_text_link_filter/plugin.json"
            ).read_text(encoding="utf-8")
        )
        steward_mapping = json.loads(
            (repository / "plugins/core.agent_runtime/plugin.json").read_text(encoding="utf-8")
        )
        provider_manifest = lock_creation_git.PluginManifest.from_source_mapping(provider_mapping)
        steward_manifest = lock_creation_git.PluginManifest.from_source_mapping(steward_mapping)
        provider = lock_creation_git.PluginCapture(
            plugin_id=provider_manifest.id,
            version=provider_manifest.version,
            source_manifest_sha256="sha256:" + "1" * 64,
            activated_manifest_digest="sha256:" + "2" * 64,
            runtime_artifact_revision="sha256:" + "3" * 64,
            manifest=provider_manifest,
        )
        steward = lock_creation_git.PluginCapture(
            plugin_id=steward_manifest.id,
            version=steward_manifest.version,
            source_manifest_sha256="sha256:" + "4" * 64,
            activated_manifest_digest="sha256:" + "5" * 64,
            runtime_artifact_revision=None,
            manifest=steward_manifest,
        )
        spec = lock_creation_git.SIDECAR_SPECS["sequential_response_transform"]
        plugins = {
            "public_text_link_filter": {
                "activated_manifest_digest": provider.activated_manifest_digest,
                "runtime_artifact_revision": provider.runtime_artifact_revision,
            }
        }

        with patch.object(
            lock_creation_git,
            "SIDECAR_SPECS",
            {"sequential_response_transform": spec},
        ):
            sidecars = lock_creation_git._derive_sidecars(
                {
                    provider.plugin_id: provider,
                    steward.plugin_id: steward,
                },
                plugins,
            )

        self.assertNotIn(
            (
                "provider.public_text_link_filter",
                "ai.branespace.provider.public_text_link_filter",
            ),
            lock_creation_git.CORE_PLUGIN_LAYOUT,
        )
        self.assertEqual(
            lock_creation_git.CATALOG_PATHS["public_text_link_filter"],
            "catalogs/public_text_link_filter",
        )
        self.assertEqual(
            lock_creation_git.LOCKED_PLUGIN_IDS["public_text_link_filter"],
            provider.plugin_id,
        )
        self.assertEqual(
            sidecars,
            {
                "sequential_response_transform": {
                    "provider_id": "ai.branespace.provider.public_text_link_filter.default",
                    "provider_plugin_id": provider.plugin_id,
                    "capability_name": "agent.run.sequential.response.transform",
                    "activated_manifest_digest": provider.activated_manifest_digest,
                    "runtime_artifact_revision": provider.runtime_artifact_revision,
                    "steward_plugin_id": steward.plugin_id,
                    "contract_id": "agent.run.sequential.response.transform.public_text.v1",
                    "contract_digest": (
                        "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
                    ),
                }
            },
        )

    def test_runtime_artifact_revision_includes_the_exact_git_executable_bit(self) -> None:
        manifest = json.dumps(
            {
                "id": "ai.branespace.test.provider",
                "name": "Test provider",
                "version": "1.0.0",
                "type": "provider",
                "entrypoints": {},
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
                "runtime_artifacts": ["runtime.py"],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        repository = lock_creation_git.ExactRepository(
            "test",
            "test",
            Path("/unused"),
            "a" * 40,
        )

        def capture(executable: bool, destination: Path):
            def pinned(_repository, relative):
                if relative.name == "plugin.json":
                    return lock_creation_git.PinnedFile(manifest, False)
                return lock_creation_git.PinnedFile(b"runtime\n", executable)

            with patch.object(lock_creation_git, "read_pinned_file", side_effect=pinned):
                return lock_creation_git._capture_plugin(
                    repository,
                    source_root=lock_creation_git.PurePosixPath("."),
                    destination=destination,
                    expected_id="ai.branespace.test.provider",
                )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            non_executable = capture(False, root / "non-executable")
            executable = capture(True, root / "executable")
        self.assertEqual(
            non_executable.source_manifest_sha256,
            executable.source_manifest_sha256,
        )
        self.assertNotEqual(
            non_executable.runtime_artifact_revision,
            executable.runtime_artifact_revision,
        )


if __name__ == "__main__":
    unittest.main()
