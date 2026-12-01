from __future__ import annotations

import base64
import json
import os
import signal
import sys
import tempfile
import unittest
from contextlib import nullcontext, suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.acceptance.web_shell_acceptance_phase_evidence import phase_evidence
from tools.web_shell.runtime_harness import binding_requests, browser, http, source_conformance
from tools.web_shell_browser_support.protocol import _validate_bounded_text

_DIGEST = "sha256:" + "a" * 64
_ORIGIN = "http://127.0.0.1:8766"


class StorageObservationTests(unittest.TestCase):
    def test_each_new_origin_requires_its_own_final_empty_postcondition(self) -> None:
        phase = browser.BrowserPhase(
            driver=_CleanupDriver(),
            session_id_sha256=_DIGEST,
            reduced_motion=False,
        )
        phase.preflight_origin(_ORIGIN)
        phase.clear_origin_storage()
        refusal = Path(browser.__file__).with_name("binding_refusal.js").read_text(encoding="utf-8")
        for script in (
            browser._STORAGE_SCRIPT,
            browser._CLEAR_STORAGE_SCRIPT,
            binding_requests._REQUESTS_SCRIPT,
            browser.webdriver_script(refusal),
        ):
            self.assertEqual(_validate_bounded_text(script, label="script"), script)
        self.assertTrue(phase.evidence()["origin_storage_postcondition_empty"])

        phase.preflight_origin("http://127.0.0.1:8767")
        with self.assertRaisesRegex(WebShellAcceptanceError, "custody is incomplete"):
            phase.evidence()

    def test_allowed_record_is_not_an_empty_postcondition_claim(self) -> None:
        phase = browser.BrowserPhase(
            driver=_CleanupDriver(),
            session_id_sha256=_DIGEST,
            reduced_motion=False,
            _preflight_empty=True,
        )
        with patch.object(browser.BrowserPhase, "storage", return_value=_storage(True)):
            phase.require_storage_postcondition(record_required=True)
        with self.assertRaisesRegex(WebShellAcceptanceError, "custody is incomplete"):
            phase.evidence()

        phase.clear_origin_storage()
        self.assertTrue(phase.evidence()["origin_storage_postcondition_empty"])

    def test_allowed_record_rejects_extra_origin_state(self) -> None:
        observed = _storage(True, local_count=1)
        with self.assertRaisesRegex(WebShellAcceptanceError, "custody failed"):
            observed.require_only_allowed_binding(record_required=True)

        phase = browser.BrowserPhase(
            driver=Mock(),
            session_id_sha256=_DIGEST,
            reduced_motion=False,
            _preflight_empty=True,
        )
        for malformed in (
            observed,
            replace(_storage(True), record_exact=False),
            replace(_storage(True), key_valid=False),
            replace(_storage(False), named_database_version=3, store_count=0),
            replace(_storage(False), store_count=4),
            replace(_storage(False), pending_count=1),
        ):
            phase._postcondition_empty = True
            with (
                self.subTest(version=malformed.named_database_version),
                patch.object(browser.BrowserPhase, "storage", return_value=malformed),
                self.assertRaises(WebShellAcceptanceError),
            ):
                phase.clear_origin_storage()
            phase.driver.execute_async_script.assert_not_called()
            with self.assertRaisesRegex(WebShellAcceptanceError, "custody is incomplete"):
                phase.evidence()

    def test_empty_store_is_allowed_only_when_no_record_is_required(self) -> None:
        observed = _storage(False)
        observed.require_only_allowed_binding(record_required=False)
        with self.assertRaises(WebShellAcceptanceError):
            observed.require_only_allowed_binding(record_required=True)

        for change in (
            {"active_count": 1},
            {"record_exact": True},
            {"key_valid": True},
            {"binding_digest": _DIGEST},
            {"pending_count": 1},
            {"hold_count": 1},
            {"database_count": 2},
            {"stores_exact": False},
            {"named_database_version": 1},
        ):
            with self.subTest(field=next(iter(change))), self.assertRaises(WebShellAcceptanceError):
                replace(observed, **change).require_only_allowed_binding(record_required=False)

    def test_storage_unavailable_requires_a_real_higher_version_database(self) -> None:
        phase = browser.BrowserPhase(
            driver=Mock(),
            session_id_sha256=_DIGEST,
            reduced_motion=False,
        )
        unavailable = replace(
            _storage(False),
            named_database_version=3,
            store_count=0,
            stores_exact=False,
            active_count=-1,
            pending_count=-1,
            hold_count=-1,
        )
        with patch.object(browser.BrowserPhase, "storage", return_value=unavailable):
            phase.require_storage_genuinely_unavailable()
        for store_count in (-1, 1):
            with (
                self.subTest(store_count=store_count),
                patch.object(
                    browser.BrowserPhase,
                    "storage",
                    return_value=replace(unavailable, store_count=store_count),
                ),
                self.assertRaises(WebShellAcceptanceError),
            ):
                phase.require_storage_genuinely_unavailable()
        with (
            patch.object(
                browser.BrowserPhase,
                "storage",
                return_value=_storage(False),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "genuinely unavailable"),
        ):
            phase.require_storage_genuinely_unavailable()


class EvidenceAndSecretCustodyTests(unittest.TestCase):
    def test_browser_evidence_rejects_an_injected_webcrypto_claim(self) -> None:
        session = _session_evidence()
        session["webcrypto_unavailable"] = True
        with self.assertRaisesRegex(WebShellAcceptanceError, "session evidence"):
            phase_evidence(
                "reattachment",
                {"real_browser_negative_count": 1},
                webdriver_sessions=(session,),
            )

    def test_reattachment_proof_is_closed_canonical_and_redacted(self) -> None:
        value = _proof_payload()
        for field in ("issued_at", "expires_at"):
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(WebShellAcceptanceError, "timestamp"),
            ):
                http.ReattachmentProof.parse(
                    value | {field: value[field][:-1] + ".000Z"}, expected_origin=_ORIGIN
                )
        proof = http.ReattachmentProof.parse(value, expected_origin=_ORIGIN)
        self.assertEqual(repr(proof), "ReattachmentProof(<redacted>)")
        self.assertNotIn(value["mac"], repr(proof))
        self.assertTrue(proof.appears_in(value["mac"].encode("ascii")))

        injected = {**value, "webcrypto_unavailable": True}
        with self.assertRaisesRegex(WebShellAcceptanceError, "proof was invalid"):
            http.ReattachmentProof.parse(injected, expected_origin=_ORIGIN)

    def test_reattachment_proof_rejects_noncanonical_base64url(self) -> None:
        value = _proof_payload()
        value["nonce"] = "_" * 43
        with self.assertRaises(WebShellAcceptanceError):
            http.ReattachmentProof.parse(value, expected_origin=_ORIGIN)

    def test_http_observation_never_repr_discloses_body(self) -> None:
        secret = b"private-response-material"
        observed = http.HttpObservation(
            status=401,
            headers=(("Cache-Control", "private, no-store"),),
            body=secret,
        )
        observed.require_no_store()
        self.assertNotIn(secret.decode(), repr(observed))

    def test_validated_response_secret_custody_is_closed_and_redacted(self) -> None:
        payload = _reattachment_result_payload()
        observed = http.HttpObservation(
            status=200,
            headers=(("Cache-Control", "private, no-store"),),
            body=json.dumps(payload, separators=(",", ":")).encode("ascii"),
        )
        custody = http.require_reattachment_result(
            observed,
            expected_origin=_ORIGIN,
        )

        self.assertEqual(repr(custody), "ResponseSecretCustody(<redacted>)")
        for secret in (
            payload["authority_token"],
            payload["presenter_session"]["presenter_session_key"],
            payload["reattachment"]["reattachment_key"],
        ):
            self.assertNotIn(secret, repr(custody))
            self.assertTrue(custody.appears_in(secret.encode("ascii")))

    def test_response_secret_custody_rejects_aliased_secrets(self) -> None:
        with self.assertRaisesRegex(WebShellAcceptanceError, "custody was invalid"):
            http.ResponseSecretCustody.parse(
                ("A" * 43, "A" * 43),
                label="test response",
            )

    def test_http_json_rejects_duplicate_keys(self) -> None:
        observed = http.HttpObservation(
            status=200,
            headers=(("Cache-Control", "no-store"),),
            body=b'{"value":1,"value":2}',
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "invalid JSON"):
            observed.json_object()

    def test_http_transport_never_retries_a_failed_request(self) -> None:
        connection = Mock()
        connection.request.side_effect = ConnectionError("private")
        with (
            patch.object(
                http.http.client,
                "HTTPConnection",
                return_value=connection,
            ) as factory,
            self.assertRaisesRegex(WebShellAcceptanceError, "probe failed"),
        ):
            http.request(_ORIGIN, "GET", "/api/v1/status")
        factory.assert_called_once()
        connection.request.assert_called_once()
        connection.close.assert_called_once()

    def test_http_probe_rejects_host_override_and_header_injection(self) -> None:
        for headers in (
            {"Host": "attacker.invalid"},
            {"X-Probe": "safe\r\nAuthorization: disclosed"},
            {"Transfer-Encoding": "chunked"},
        ):
            with (
                self.subTest(headers=tuple(headers)),
                self.assertRaisesRegex(WebShellAcceptanceError, "headers"),
            ):
                http.request(
                    _ORIGIN,
                    "GET",
                    "/api/v1/status",
                    headers=headers,
                )


class SourceConformanceCustodyTests(unittest.TestCase):
    def test_webcrypto_conformance_runs_the_retained_closure_without_installing(self) -> None:
        context = SimpleNamespace(
            spec=SimpleNamespace(node_executable=Path("/qualified/node")),
        )
        with (
            patch.object(source_conformance, "_require_source_current"),
            patch.object(source_conformance, "_copy_web_conformance_source"),
            patch.object(
                source_conformance,
                "_qualified_node_modules",
                return_value=nullcontext(Path("/qualified/node_modules")),
            ) as closure,
            patch.object(source_conformance, "_run") as run,
            patch.object(source_conformance, "_conformance_digest", return_value=_DIGEST),
        ):
            self.assertEqual(
                source_conformance.require_webcrypto_unavailable_conformance(context),
                _DIGEST,
            )

        closure.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(
            command[:3],
            (
                "/qualified/node",
                "/qualified/node_modules/vitest/vitest.mjs",
                "run",
            ),
        )
        self.assertIn("--no-cache", command)
        self.assertEqual(command[command.index("--configLoader") + 1], "runner")

    def test_generation_conformance_uses_installed_python_with_a_bound(self) -> None:
        context = SimpleNamespace(
            installed_python=Path("/exact/installed/python"),
            spec=SimpleNamespace(runtime_pin="a" * 40),
            captures={"core_wheel": SimpleNamespace(sha256=_DIGEST)},
        )
        with (
            patch.object(source_conformance, "_require_source_current"),
            patch.object(source_conformance, "_capture_regular", return_value=b"source"),
            patch.object(source_conformance, "_run") as run,
        ):
            digest = source_conformance.require_same_origin_generation_conformance(context)

        self.assertTrue(digest.startswith("sha256:"))
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ("/exact/installed/python", "-m", "unittest"))
        self.assertEqual(
            run.call_args.kwargs["timeout_seconds"],
            source_conformance._TEST_TIMEOUT_SECONDS,
        )

    def test_generation_conformance_fails_without_installed_python(self) -> None:
        context = SimpleNamespace(installed_python=None)
        with (
            patch.object(source_conformance, "_require_source_current"),
            self.assertRaisesRegex(WebShellAcceptanceError, "installed Python"),
        ):
            source_conformance.require_same_origin_generation_conformance(context)

    def test_web_source_copy_omits_dependency_and_build_trees(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            source = root / "source"
            required = (
                "shell/web/package.json",
                "shell/web/package-lock.json",
                "shell/web/tsconfig.json",
                "shell/web/vite.config.ts",
                "shell/web/serving/devShellProxy.ts",
                "shell/web/serving/preparationHeader.mjs",
                "shell/web/public/plugin-view-host.html",
                "shell/web/public/plugin-app-bootstrap.js",
                "shell/web/public/plugin-app-host.html",
                "shell/web/public/plugin-worker-app-host.html",
                "branespace/release_identity/__init__.py",
                "shell/web/src/production.ts",
            )
            excluded = (
                "shell/web/node_modules/ambient.js",
                "shell/web/dist/stale.js",
                "shell/web/.env.test",
                "shell/web/public/unrelated.js",
                "shell/web/serving/unrelated.ts",
                "branespace/release_identity/unrelated.py",
            )
            for name in (*required, *excluded):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())

            destination = root / "destination"
            web = source_conformance._copy_web_conformance_source(source, destination)
            self.assertEqual(web, destination / "shell/web")
            self.assertEqual(
                {
                    p.relative_to(destination).as_posix(): p.read_bytes()
                    for p in destination.rglob("*")
                    if p.is_file()
                },
                {name: name.encode() for name in required},
            )

            identity = source / "branespace/release_identity"
            identity.rename(root / "elsewhere")
            identity.symlink_to(root / "elsewhere", target_is_directory=True)
            with self.assertRaisesRegex(WebShellAcceptanceError, "source file"):
                source_conformance._copy_web_conformance_source(source, root / "aliased")
            identity.unlink()
            with self.assertRaisesRegex(WebShellAcceptanceError, "source file"):
                source_conformance._copy_web_conformance_source(source, root / "missing")

    def test_tree_copy_rejects_symlink_source_members(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            source = root / "source"
            source.mkdir()
            (source / "regular").write_text("safe", encoding="utf-8")
            (source / "escape").symlink_to(root / "outside")
            with self.assertRaisesRegex(WebShellAcceptanceError, "unsafe"):
                source_conformance._copy_regular_tree(source, root / "destination")

    def test_qualified_closure_binding_uses_and_revalidates_retained_a(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            web = root / "web"
            web.mkdir()
            selected = root / "retained-a" / "node_modules"
            selected.mkdir(parents=True)
            identity = SimpleNamespace(
                artifact_sha256=_DIGEST,
                manifest_sha256="sha256:" + "b" * 64,
            )
            workspace = SimpleNamespace(
                selected_node_modules=selected,
                validate_selected_artifact=Mock(return_value=identity),
            )
            context = SimpleNamespace(
                artifact_workspace=workspace,
                captures={"shell_archive": SimpleNamespace(contents=b"selected archive")},
            )

            with source_conformance._qualified_node_modules(context, web) as bound:
                self.assertEqual(bound, selected)
                self.assertTrue((web / "node_modules").is_symlink())
                self.assertEqual((web / "node_modules").resolve(strict=True), selected)

            self.assertFalse(os.path.lexists(web / "node_modules"))
            self.assertEqual(workspace.validate_selected_artifact.call_count, 2)
            workspace.validate_selected_artifact.assert_called_with(b"selected archive")

    def test_qualified_closure_binding_rejects_a_retargeted_link(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            web = root / "web"
            web.mkdir()
            selected = root / "retained-a" / "node_modules"
            selected.mkdir(parents=True)
            other = root / "mismatched" / "node_modules"
            other.mkdir(parents=True)
            identity = SimpleNamespace(
                artifact_sha256=_DIGEST,
                manifest_sha256="sha256:" + "b" * 64,
            )
            workspace = SimpleNamespace(
                selected_node_modules=selected,
                validate_selected_artifact=Mock(return_value=identity),
            )
            context = SimpleNamespace(
                artifact_workspace=workspace,
                captures={"shell_archive": SimpleNamespace(contents=b"selected archive")},
            )

            with (
                self.assertRaisesRegex(WebShellAcceptanceError, "closure changed"),
                source_conformance._qualified_node_modules(context, web),
            ):
                binding = web / "node_modules"
                binding.unlink()
                binding.symlink_to(other, target_is_directory=True)

            self.assertFalse(os.path.lexists(web / "node_modules"))
            self.assertEqual(workspace.validate_selected_artifact.call_count, 2)

    def test_qualified_closure_binding_rejects_post_test_drift(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            web = root / "web"
            web.mkdir()
            selected = root / "retained-a" / "node_modules"
            selected.mkdir(parents=True)
            identity = SimpleNamespace(
                artifact_sha256=_DIGEST,
                manifest_sha256="sha256:" + "b" * 64,
            )
            workspace = SimpleNamespace(
                selected_node_modules=selected,
                validate_selected_artifact=Mock(
                    side_effect=(identity, WebShellAcceptanceError("synthetic drift"))
                ),
            )
            context = SimpleNamespace(
                artifact_workspace=workspace,
                captures={"shell_archive": SimpleNamespace(contents=b"selected archive")},
            )

            with (
                self.assertRaisesRegex(WebShellAcceptanceError, "closure changed"),
                source_conformance._qualified_node_modules(context, web),
            ):
                pass

            self.assertFalse(os.path.lexists(web / "node_modules"))
            self.assertEqual(workspace.validate_selected_artifact.call_count, 2)

    def test_qualified_closure_is_revalidated_when_the_test_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            web = root / "web"
            web.mkdir()
            selected = root / "retained-a" / "node_modules"
            selected.mkdir(parents=True)
            identity = SimpleNamespace(
                artifact_sha256=_DIGEST,
                manifest_sha256="sha256:" + "b" * 64,
            )
            workspace = SimpleNamespace(
                selected_node_modules=selected,
                validate_selected_artifact=Mock(return_value=identity),
            )
            context = SimpleNamespace(
                artifact_workspace=workspace,
                captures={"shell_archive": SimpleNamespace(contents=b"selected archive")},
            )

            with (
                self.assertRaisesRegex(RuntimeError, "synthetic test failure"),
                source_conformance._qualified_node_modules(context, web),
            ):
                raise RuntimeError("synthetic test failure")

            self.assertFalse(os.path.lexists(web / "node_modules"))
            self.assertEqual(workspace.validate_selected_artifact.call_count, 2)

    def test_failed_unit_command_cannot_produce_a_conformance_digest(self) -> None:
        with (
            patch.object(
                source_conformance,
                "run_process_no_output",
                side_effect=source_conformance.ReleaseValidationError("failed"),
            ) as run,
            self.assertRaisesRegex(WebShellAcceptanceError, "conformance failed"),
        ):
            source_conformance._run(
                ("/exact/node", "test"),
                cwd=Path("/private/work"),
                environment={},
                timeout_seconds=1.0,
                label="source conformance",
            )
        run.assert_called_once_with(
            ("/exact/node", "test"),
            cwd=Path("/private/work"),
            environment={},
            timeout_seconds=1.0,
            label="source conformance",
        )

    @unittest.skipUnless(hasattr(os, "killpg"), "requires POSIX process groups")
    def test_successful_leader_cannot_leave_a_same_session_descendant(self) -> None:
        child_code = "\n".join(
            (
                "import json, os, pathlib, sys, time",
                "marker = pathlib.Path(sys.argv[1])",
                "temporary = marker.with_suffix('.tmp')",
                "temporary.write_text(json.dumps({",
                "    'pid': os.getpid(),",
                "    'parent_pid': os.getppid(),",
                "    'process_group': os.getpgrp(),",
                "    'session': os.getsid(0),",
                "}), encoding='utf-8')",
                "os.replace(temporary, marker)",
                "time.sleep(60)",
            )
        )
        leader_code = "\n".join(
            (
                "import pathlib, subprocess, sys, time",
                "marker = pathlib.Path(sys.argv[1])",
                "subprocess.Popen(",
                "    (sys.executable, '-I', '-B', '-c', sys.argv[2], str(marker)),",
                "    close_fds=True,",
                "    stdin=subprocess.DEVNULL,",
                "    stdout=subprocess.DEVNULL,",
                "    stderr=subprocess.DEVNULL,",
                ")",
                "deadline = time.monotonic() + 2.0",
                "while not marker.is_file() and time.monotonic() < deadline:",
                "    time.sleep(0.01)",
                "raise SystemExit(0 if marker.is_file() else 3)",
            )
        )

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            marker = root / "descendant.json"
            descendant_pid: int | None = None
            try:
                with self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "source conformance failed",
                ):
                    source_conformance._run(
                        (
                            sys.executable,
                            "-I",
                            "-B",
                            "-c",
                            leader_code,
                            str(marker),
                            child_code,
                        ),
                        cwd=root,
                        environment=source_conformance._closed_environment(root, root),
                        timeout_seconds=5.0,
                        label="source conformance",
                    )
                topology = json.loads(marker.read_text(encoding="utf-8"))
                descendant_pid = topology["pid"]
                process_group = topology["process_group"]
                self.assertEqual(process_group, topology["session"])
                self.assertEqual(process_group, topology["parent_pid"])
                self.assertNotEqual(descendant_pid, process_group)
                with self.assertRaises(ProcessLookupError):
                    os.killpg(process_group, 0)
            finally:
                if descendant_pid is None and marker.is_file():
                    descendant_pid = json.loads(marker.read_text(encoding="utf-8"))["pid"]
                if descendant_pid is not None:
                    with suppress(ProcessLookupError):
                        os.kill(descendant_pid, signal.SIGKILL)


class _CleanupDriver:
    def navigate(self, _url: str) -> None:
        pass

    def execute_async_script(
        self,
        script: str,
        *,
        timeout_seconds: float,
        arguments=(),
    ) -> object:
        del timeout_seconds, arguments
        if script == browser._STORAGE_SCRIPT:
            return {
                "databaseCount": 0,
                "namedDatabaseCount": 0,
                "namedDatabaseVersion": None,
                "storeCount": -1,
                "storesExact": False,
                "activeCount": -1,
                "pendingCount": -1,
                "holdCount": -1,
                "recordExact": False,
                "keyValid": False,
                "bindingDigest": None,
                "localCount": 0,
                "sessionCount": 0,
                "cookieEmpty": True,
                "cacheCount": 0,
                "serviceWorkerCount": 0,
            }
        if script == browser._CLEAR_STORAGE_SCRIPT:
            return True
        if script == browser._PREFLIGHT_SCRIPT:
            return {
                "databaseCount": 0,
                "localCount": 0,
                "sessionCount": 0,
                "cookieEmpty": True,
                "cacheCount": 0,
                "serviceWorkerCount": 0,
            }
        raise AssertionError("unexpected browser script")


def _storage(record: bool, *, local_count: int = 0) -> browser.StorageObservation:
    return browser.StorageObservation(
        database_count=1,
        named_database_count=1,
        named_database_version=2,
        store_count=3,
        stores_exact=True,
        active_count=int(record),
        pending_count=0,
        hold_count=0,
        record_exact=record,
        key_valid=record,
        binding_digest=_DIGEST if record else None,
        local_count=local_count,
        session_count=0,
        cookie_empty=True,
        cache_count=0,
        service_worker_count=0,
    )


def _session_evidence() -> dict[str, object]:
    return {
        "session_id_sha256": _DIGEST,
        "fresh_w3c_session": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": False,
    }


def _proof_payload() -> dict[str, object]:
    return {
        "schema_id": "shell.session_reattachment_proof.v1",
        "schema_version": 1,
        "reattachment_id": "30000000-0000-4000-8000-000000000003",
        "shell_origin": _ORIGIN,
        "nonce": "A" * 43,
        "issued_at": "2026-08-25T07:00:00Z",
        "expires_at": "2026-08-25T07:00:30Z",
        "mac": "hmac-sha256:" + "b" * 64,
    }


def _reattachment_result_payload() -> dict[str, object]:
    issued = "2026-08-25T07:00:00Z"
    expires = "2026-08-25T15:00:00Z"
    return {
        "schema_id": "shell.session_reattachment_result.v1",
        "schema_version": 1,
        "authorization_scheme": "Bearer",
        "authority_token": "authority-token-material",
        "presenter_session": {
            "schema_id": "agent.run.web_shell_presenter_session.v1",
            "schema_version": 1,
            "presenter_session_id": "10000000-0000-4000-8000-000000000001",
            "presenter_session_key": _base64url_key(1),
            "shell_origin": _ORIGIN,
            "actor_id": "local.node.operator",
            "authority_scope": "local.node.operator",
            "issued_at": issued,
            "expires_at": expires,
        },
        "reattachment": {
            "schema_id": "shell.session_reattachment.v1",
            "schema_version": 1,
            "reattachment_id": "20000000-0000-4000-8000-000000000002",
            "reattachment_key": _base64url_key(2),
            "shell_origin": _ORIGIN,
            "issued_at": issued,
            "expires_at": expires,
        },
    }


def _base64url_key(fill: int) -> str:
    return base64.urlsafe_b64encode(bytes([fill]) * 32).rstrip(b"=").decode("ascii")


if __name__ == "__main__":
    unittest.main()
