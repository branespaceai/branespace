from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import list_plugins
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RUNTIME_ARTIFACT_DRIFT,
    ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
    ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
    PluginActivationError,
    PluginActivationService,
    PluginRuntimeArtifactPhaseResult,
    activation_statuses_from_events,
    manifest_contract_digest,
    manifest_contract_payload,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)

PLUGIN_ID = "ai.branespace.fixture.runtime_artifacts"
MANIFEST_PATH = "/fixture/plugins/runtime-artifacts/plugin.json"
REVISION_A = "sha256:" + "a" * 64
REVISION_B = "sha256:" + "b" * 64
OMITTED = object()


class RuntimeArtifactManifestTests(unittest.TestCase):
    def test_omitted_and_explicit_empty_runtime_artifacts_preserve_legacy_digest(self) -> None:
        omitted = plugin_manifest()
        explicit_empty = plugin_manifest(runtime_artifacts=[])

        omitted_payload = manifest_contract_payload(omitted)
        explicit_empty_payload = manifest_contract_payload(explicit_empty)

        self.assertEqual(omitted.runtime_artifacts, ())
        self.assertEqual(explicit_empty.runtime_artifacts, ())
        self.assertNotIn("runtime_artifacts", omitted_payload)
        self.assertNotIn("runtime_artifacts", explicit_empty_payload)
        self.assertEqual(omitted_payload, explicit_empty_payload)
        self.assertEqual(
            manifest_contract_digest(omitted), manifest_contract_digest(explicit_empty)
        )
        self.assertEqual(
            manifest_contract_digest(omitted),
            "sha256:c0e952141a8718c4a5711ae79974f577e1c5add353bc4e1569592b1aef61db18",
        )

    def test_omitted_and_explicit_empty_provider_runtime_artifacts_preserve_digest(
        self,
    ) -> None:
        omitted = plugin_manifest(runtime_artifacts=["runtime.py"])
        explicit_empty = plugin_manifest(
            runtime_artifacts=["runtime.py"],
            provider_runtime_artifacts=[],
        )

        self.assertEqual(omitted.provider_runtime_artifacts, ())
        self.assertEqual(explicit_empty.provider_runtime_artifacts, ())
        self.assertNotIn("provider_runtime_artifacts", manifest_contract_payload(omitted))
        self.assertNotIn(
            "provider_runtime_artifacts",
            manifest_contract_payload(explicit_empty),
        )
        self.assertEqual(
            manifest_contract_digest(omitted),
            manifest_contract_digest(explicit_empty),
        )

    def test_provider_runtime_artifacts_are_closed_sorted_and_digest_visible(self) -> None:
        declarations = [
            {
                "provider_id": "ai.branespace.fixture.zeta",
                "capability_name": "model.embed",
                "artifact_paths": ["runtime.py", "shared.py"],
            },
            {
                "provider_id": "ai.branespace.fixture.alpha",
                "capability_name": "model.embed",
                "artifact_paths": ["runtime.py"],
            },
        ]
        manifest = plugin_manifest(
            runtime_artifacts=["shared.py", "runtime.py", "unrelated.py"],
            provider_runtime_artifacts=declarations,
            provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
        )
        equivalent = plugin_manifest(
            runtime_artifacts=["unrelated.py", "runtime.py", "shared.py"],
            provider_runtime_artifacts=list(reversed(declarations)),
            provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
        )
        without_declarations = plugin_manifest(
            runtime_artifacts=["shared.py", "runtime.py", "unrelated.py"],
            provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
        )

        self.assertEqual(
            tuple(item.provider_id for item in manifest.provider_runtime_artifacts),
            ("ai.branespace.fixture.alpha", "ai.branespace.fixture.zeta"),
        )
        self.assertEqual(
            manifest.provider_runtime_artifacts[1].artifact_paths,
            ("runtime.py", "shared.py"),
        )
        self.assertEqual(
            manifest_contract_payload(manifest)["provider_runtime_artifacts"],
            [
                {
                    "provider_id": "ai.branespace.fixture.alpha",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py"],
                },
                {
                    "provider_id": "ai.branespace.fixture.zeta",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py", "shared.py"],
                },
            ],
        )
        self.assertEqual(manifest_contract_digest(manifest), manifest_contract_digest(equivalent))
        self.assertNotEqual(
            manifest_contract_digest(manifest),
            manifest_contract_digest(without_declarations),
        )

    def test_manifest_rejects_invalid_provider_runtime_artifacts(self) -> None:
        valid = {
            "provider_id": "ai.branespace.fixture.embedding",
            "capability_name": "model.embed",
            "artifact_paths": ["runtime.py"],
        }
        cases = (
            ("not a list", {}, "must be a list"),
            ("item not an object", [7], "items must be objects"),
            (
                "missing field",
                [{"provider_id": valid["provider_id"], "capability_name": "model.embed"}],
                "missing fields: artifact_paths",
            ),
            (
                "unknown field",
                [valid | {"extra": True}],
                "unknown fields: extra",
            ),
            (
                "unsupported capability",
                [valid | {"capability_name": "model.infer"}],
                "capability_name is not supported",
            ),
            (
                "empty subset",
                [valid | {"artifact_paths": []}],
                "artifact_paths must not be empty",
            ),
            (
                "path outside whole runtime",
                [valid | {"artifact_paths": ["other.py"]}],
                "must be a subset",
            ),
            (
                "duplicate identity",
                [valid, dict(valid)],
                "duplicate provider and capability identities",
            ),
        )
        for label, declarations, expected in cases:
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    expected,
                ),
            ):
                plugin_manifest(
                    runtime_artifacts=["runtime.py"],
                    provider_runtime_artifacts=declarations,
                    provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
                )

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "must reference a capability provided",
        ):
            plugin_manifest(
                runtime_artifacts=["runtime.py"],
                provider_runtime_artifacts=[valid],
            )

    def test_runtime_artifact_paths_are_sorted_and_visible_in_manifest_digest(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py", "pkg/zeta.py", "pkg/alpha.py"])
        equivalent = plugin_manifest(
            runtime_artifacts=["pkg/alpha.py", "runtime.py", "pkg/zeta.py"]
        )
        changed = plugin_manifest(runtime_artifacts=["runtime.py", "pkg/alpha.py"])

        self.assertEqual(
            manifest.runtime_artifacts,
            ("pkg/alpha.py", "pkg/zeta.py", "runtime.py"),
        )
        self.assertEqual(
            manifest_contract_payload(manifest)["runtime_artifacts"],
            ["pkg/alpha.py", "pkg/zeta.py", "runtime.py"],
        )
        self.assertEqual(manifest_contract_digest(manifest), manifest_contract_digest(equivalent))
        self.assertNotEqual(manifest_contract_digest(manifest), manifest_contract_digest(changed))

    def test_manifest_rejects_invalid_runtime_artifact_paths(self) -> None:
        invalid_values: tuple[tuple[str, object, str], ...] = (
            ("string instead of list", "runtime.py", "must be a list"),
            ("mapping instead of list", {}, "must be a list"),
            ("null instead of list", None, "must be a list"),
            ("empty path", [""], "must not be empty"),
            ("absolute path", ["/runtime.py"], "empty segments"),
            ("trailing slash", ["pkg/"], "empty segments"),
            ("repeated slash", ["pkg//runtime.py"], "empty segments"),
            ("current-directory segment", ["./runtime.py"], "dot segments"),
            ("parent-directory segment", ["pkg/../runtime.py"], "dot segments"),
            ("backslash", [r"pkg\runtime.py"], "must not contain backslashes"),
            ("NUL", ["pkg/\x00runtime.py"], "must not contain NUL"),
            ("non-string item", [7], "must be strings"),
            ("duplicate path", ["runtime.py", "runtime.py"], "duplicate paths"),
            (
                "too many segments",
                ["/".join(["pkg"] * 17)],
                "must not exceed 16 segments",
            ),
            (
                "oversized component",
                ["a" * 256],
                "components must not exceed 255 UTF-8 bytes",
            ),
            (
                "non-scalar Unicode",
                ["runtime_\ud800.py"],
                "only Unicode scalar values",
            ),
        )

        for label, value, message in invalid_values:
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(PluginManifestValidationError, message),
            ):
                plugin_manifest(runtime_artifacts=value)


class RuntimeArtifactActivationServiceTests(unittest.TestCase):
    def test_runtime_artifact_phase_is_required_failed_and_current(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        digest = manifest_contract_digest(manifest)

        required, required_events = activate_with_service(manifest=manifest)
        failed, failed_events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=PluginRuntimeArtifactPhaseResult.failed(
                plugin_id=PLUGIN_ID,
                manifest_digest=digest,
                artifact_paths=manifest.runtime_artifacts,
                failure_detail="declared runtime artifact could not be read.",
            ),
        )
        current, current_events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
        )

        self.assertFalse(required.activated)
        self.assertEqual(required.failure_code, ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED)
        self.assertEqual(required_events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

        self.assertFalse(failed.activated)
        self.assertEqual(failed.failure_code, ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED)
        self.assertEqual(failed.failure_detail, "declared runtime artifact could not be read.")
        self.assertEqual(failed_events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

        self.assertTrue(current.activated)
        self.assertEqual(current.runtime_artifact_revision, REVISION_A)
        self.assertEqual(current_events[0].event_type, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE)

    def test_stale_or_foreign_runtime_artifact_phase_is_not_current(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        digest = manifest_contract_digest(manifest)
        phases = (
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id="ai.branespace.fixture.other",
                manifest_digest=digest,
                artifact_paths=manifest.runtime_artifacts,
                runtime_artifact_revision=REVISION_A,
            ),
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id=PLUGIN_ID,
                manifest_digest="sha256:" + "c" * 64,
                artifact_paths=manifest.runtime_artifacts,
                runtime_artifact_revision=REVISION_A,
            ),
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id=PLUGIN_ID,
                manifest_digest=digest,
                artifact_paths=("different.py",),
                runtime_artifact_revision=REVISION_A,
            ),
        )

        for phase in phases:
            with self.subTest(phase=phase):
                result, events = activate_with_service(
                    manifest=manifest,
                    runtime_artifact_phase_result=phase,
                )

                self.assertFalse(result.activated)
                self.assertEqual(
                    result.failure_code,
                    ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
                )
                self.assertEqual(len(events), 1)

    def test_success_event_pins_exact_revision_without_artifact_content(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["pkg/helper.py", "runtime.py"])
        result, events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
        )

        self.assertTrue(result.activated)
        self.assertEqual(result.runtime_artifact_revision, REVISION_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0].payload,
            {
                "plugin_id": PLUGIN_ID,
                "name": PLUGIN_ID,
                "version": "0.1.0",
                "manifest_path": MANIFEST_PATH,
                "manifest_digest": manifest_contract_digest(manifest),
                "runtime_artifact_revision": REVISION_A,
                "provider_runtime_artifacts": [],
            },
        )
        self.assertNotIn("runtime_artifacts", events[0].payload)
        self.assertNotIn("artifact_bytes", events[0].payload)

    def test_success_event_records_normalized_provider_runtime_artifacts(self) -> None:
        manifest = plugin_manifest(
            runtime_artifacts=["shared.py", "runtime.py"],
            provider_runtime_artifacts=[
                {
                    "provider_id": "ai.branespace.fixture.zeta",
                    "capability_name": "model.embed",
                    "artifact_paths": ["shared.py", "runtime.py"],
                },
                {
                    "provider_id": "ai.branespace.fixture.alpha",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py"],
                },
            ],
            provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
        )

        result, events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
        )

        self.assertTrue(result.activated)
        self.assertEqual(
            events[0].payload["provider_runtime_artifacts"],
            [
                {
                    "provider_id": "ai.branespace.fixture.alpha",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py"],
                },
                {
                    "provider_id": "ai.branespace.fixture.zeta",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py", "shared.py"],
                },
            ],
        )

    def test_runtime_artifact_phase_rejects_malformed_revisions(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        malformed: tuple[object, ...] = (
            None,
            True,
            7,
            "",
            "sha256:short",
            "sha256:" + "A" * 64,
            "sha512:" + "a" * 64,
            "sha256:" + "g" * 64,
        )

        for revision in malformed:
            with self.subTest(revision=revision), self.assertRaises(PluginActivationError):
                PluginRuntimeArtifactPhaseResult.completed(
                    plugin_id=PLUGIN_ID,
                    manifest_digest=manifest_contract_digest(manifest),
                    artifact_paths=manifest.runtime_artifacts,
                    runtime_artifact_revision=revision,  # type: ignore[arg-type]
                )

    def test_final_host_stage_verification_is_required_before_success(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])

        result, events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
            runtime_artifact_phase_valid=False,
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED)
        self.assertEqual(events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_event_fold_rejects_malformed_persisted_revisions(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        malformed: tuple[object, ...] = (
            True,
            7,
            "sha256:short",
            "sha256:" + "A" * 64,
            "sha512:" + "a" * 64,
        )

        for revision in malformed:
            with self.subTest(revision=revision):
                persisted = activation_event(
                    sequence=1,
                    manifest=manifest,
                    revision=revision,
                )
                with self.assertRaises(PluginActivationError):
                    activation_statuses_from_events((persisted,))

    def test_same_manifest_and_revision_is_idempotent(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        existing = activation_event(
            sequence=1,
            manifest=manifest,
            revision=REVISION_A,
        )

        result, events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
            existing_events=(existing,),
            next_event_sequence=2,
        )

        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        self.assertFalse(result.event_appended)
        self.assertEqual(result.runtime_artifact_revision, REVISION_A)
        self.assertEqual(events, ())

    def test_changed_revision_for_same_release_records_drift_and_deactivates_plugin(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        lifecycle = lifecycle_record()
        existing = activation_event(
            sequence=1,
            manifest=manifest,
            revision=REVISION_A,
        )

        result, appended = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_B),
            existing_events=(existing,),
            next_event_sequence=2,
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_RUNTIME_ARTIFACT_DRIFT)
        self.assertEqual(result.runtime_artifact_revision, None)
        self.assertEqual(len(appended), 1)
        self.assertEqual(appended[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.assertEqual(
            appended[0].payload["failure_code"],
            ACTIVATION_RUNTIME_ARTIFACT_DRIFT,
        )
        self.assertNotIn("runtime_artifact_revision", appended[0].payload)

        statuses = activation_statuses_from_events((existing, *appended))
        status = statuses[PLUGIN_ID]
        self.assertFalse(status.activated)
        self.assertEqual(status.runtime_artifact_revision, None)
        self.assertEqual(status.failure_code, ACTIVATION_RUNTIME_ARTIFACT_DRIFT)
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path=MANIFEST_PATH,
                manifest=manifest,
                statuses=statuses,
            )
        )

        retry, retry_events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_B),
            existing_events=(existing, *appended),
            next_event_sequence=3,
        )

        self.assertFalse(retry.activated)
        self.assertEqual(retry.failure_code, ACTIVATION_RUNTIME_ARTIFACT_DRIFT)
        self.assertEqual(len(retry_events), 1)
        self.assertEqual(retry_events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)


class RuntimeArtifactActivationCommandTests(unittest.TestCase):
    def test_activation_command_stages_exact_declared_bytes_and_events_contain_no_bytes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            artifact_contents = {
                "runtime.py": b"RUNTIME_ARTIFACT_SENTINEL = 'primary-v1'\n",
                "pkg/helper.py": b"HELPER_ARTIFACT_SENTINEL = 'helper-v1'\n\x00",
            }
            write_plugin_release(
                source_root,
                version="0.1.0",
                artifact_contents=artifact_contents,
                declared_paths=("runtime.py", "pkg/helper.py"),
                extra_files={"undeclared.py": b"must not be staged\n"},
            )
            install_enable(app_home, source_root)

            result = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )

            self.assertTrue(result.activated)
            self.assertIsNotNone(result.runtime_artifact_revision)
            staged = verify_plugin_runtime_artifact_stage(
                app_home=app_home,
                plugin_id=PLUGIN_ID,
                runtime_artifact_revision=required_revision(result.runtime_artifact_revision),
            )
            self.assertEqual(
                tuple(artifact.path for artifact in staged.artifacts),
                ("pkg/helper.py", "runtime.py"),
            )
            for relative_path, expected in artifact_contents.items():
                self.assertEqual((staged.root_path / relative_path).read_bytes(), expected)
            self.assertFalse((staged.root_path / "undeclared.py").exists())

            source_runtime = source_root / "runtime-artifacts" / "runtime.py"
            source_runtime.write_bytes(b"source changed after activation\n")
            self.assertEqual(
                (staged.root_path / "runtime.py").read_bytes(),
                artifact_contents["runtime.py"],
            )

            persisted_events = all_events(app_home)
            serialized_events = json.dumps(
                [to_json_compatible(event.payload) for event in persisted_events],
                sort_keys=True,
            )
            for content in artifact_contents.values():
                self.assertNotIn(content.decode("utf-8", errors="ignore"), serialized_events)
            self.assertNotIn("RUNTIME_ARTIFACT_SENTINEL", serialized_events)
            self.assertNotIn("HELPER_ARTIFACT_SENTINEL", serialized_events)
            activation = activation_events(app_home)[-1]
            self.assertEqual(
                set(activation.payload),
                {
                    "plugin_id",
                    "name",
                    "version",
                    "manifest_path",
                    "manifest_digest",
                    "runtime_artifact_revision",
                    "provider_runtime_artifacts",
                },
            )

    def test_same_release_runtime_drift_remains_blocked_across_retries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_plugin_release(
                source_root,
                version="0.1.0",
                artifact_contents={"runtime.py": b"VALUE = 'release-a'\n"},
                declared_paths=("runtime.py",),
            )
            install_enable(app_home, source_root)
            initial = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            self.assertTrue(initial.activated)

            runtime_path = source_root / "runtime-artifacts" / "runtime.py"
            runtime_path.write_bytes(b"VALUE = 'release-b'\n")
            first_retry = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            second_retry = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )

            self.assertFalse(first_retry.activated)
            self.assertFalse(second_retry.activated)
            self.assertEqual(first_retry.failure_code, ACTIVATION_RUNTIME_ARTIFACT_DRIFT)
            self.assertEqual(second_retry.failure_code, ACTIVATION_RUNTIME_ARTIFACT_DRIFT)
            entry = list_plugins(
                home=app_home,
                plugin_source_roots=(source_root,),
            ).entries[0]
            self.assertFalse(entry.activated)
            self.assertEqual(
                entry.activation_failure_code,
                ACTIVATION_RUNTIME_ARTIFACT_DRIFT,
            )
            events = activation_events(app_home)
            self.assertEqual(
                [event.event_type for event in events],
                [
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                ],
            )

    def test_fresh_database_read_and_event_fold_preserve_runtime_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_plugin_release(
                source_root,
                version="0.1.0",
                artifact_contents={"runtime.py": b"VALUE = 'fresh-process'\n"},
                declared_paths=("runtime.py",),
            )
            install_enable(app_home, source_root)
            result = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            expected_revision = required_revision(result.runtime_artifact_revision)

            with closing(connect_database(database_path(app_home))) as fresh_connection:
                fresh_events = SQLiteEventStore(fresh_connection).list_events_by_type(
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    )
                )
            fresh_status = activation_statuses_from_events(fresh_events)[PLUGIN_ID]

            self.assertTrue(fresh_status.activated)
            self.assertEqual(fresh_status.runtime_artifact_revision, expected_revision)
            self.assertEqual(fresh_status.manifest_digest, result.manifest_digest)
            self.assertEqual(fresh_status.version, "0.1.0")

    def test_release_replacement_can_activate_new_runtime_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            old_source_root = root / "plugins-old"
            new_source_root = root / "plugins-new"
            old_bytes = b"VALUE = 'release-v1'\n"
            new_bytes = b"VALUE = 'release-v2'\n"
            write_plugin_release(
                old_source_root,
                version="0.1.0",
                artifact_contents={"runtime.py": old_bytes},
                declared_paths=("runtime.py",),
            )
            install_enable(app_home, old_source_root)
            old_activation = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(old_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            old_revision = required_revision(old_activation.runtime_artifact_revision)

            write_plugin_release(
                new_source_root,
                version="0.1.1",
                artifact_contents={"runtime.py": new_bytes},
                declared_paths=("runtime.py",),
            )
            replacement = install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(new_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            self.assertTrue(replacement.release_replaced)
            self.assertEqual(replacement.state, PluginLifecycleState.INSTALLED.value)
            enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            new_activation = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(new_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            new_revision = required_revision(new_activation.runtime_artifact_revision)

            self.assertTrue(new_activation.activated)
            self.assertFalse(new_activation.already_activated)
            self.assertTrue(new_activation.event_appended)
            self.assertNotEqual(new_revision, old_revision)
            self.assertNotEqual(new_activation.manifest_digest, old_activation.manifest_digest)
            self.assertEqual(
                (
                    verify_plugin_runtime_artifact_stage(
                        app_home=app_home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=old_revision,
                    ).root_path
                    / "runtime.py"
                ).read_bytes(),
                old_bytes,
            )
            self.assertEqual(
                (
                    verify_plugin_runtime_artifact_stage(
                        app_home=app_home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=new_revision,
                    ).root_path
                    / "runtime.py"
                ).read_bytes(),
                new_bytes,
            )

            events = activation_events(app_home)
            successful_events = tuple(
                event
                for event in events
                if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
            )
            self.assertEqual(len(successful_events), 2)
            self.assertEqual(
                [event.payload["runtime_artifact_revision"] for event in successful_events],
                [old_revision, new_revision],
            )
            status = activation_statuses_from_events(events)[PLUGIN_ID]
            self.assertTrue(status.activated)
            self.assertEqual(status.version, "0.1.1")
            self.assertEqual(status.runtime_artifact_revision, new_revision)


class RecordingEventAppender:
    def __init__(self, *, next_sequence: int = 1) -> None:
        self._next_sequence = next_sequence
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        record = Event(
            sequence=self._next_sequence,
            id=f"event-{self._next_sequence}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
            created_at="2026-07-11T00:00:00.000Z",
        )
        self._next_sequence += 1
        self.events.append(record)
        return record


class NullTransactionManager:
    def transaction(self):
        return nullcontext()


def plugin_manifest(
    *,
    version: str = "0.1.0",
    runtime_artifacts: object = OMITTED,
    provider_runtime_artifacts: object = OMITTED,
    provided_capabilities: object = OMITTED,
) -> PluginManifest:
    data: dict[str, object] = {
        "id": PLUGIN_ID,
        "name": PLUGIN_ID,
        "version": version,
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [] if provided_capabilities is OMITTED else provided_capabilities,
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if runtime_artifacts is not OMITTED:
        data["runtime_artifacts"] = runtime_artifacts
    if provider_runtime_artifacts is not OMITTED:
        data["provider_runtime_artifacts"] = provider_runtime_artifacts
    return PluginManifest.from_mapping(data)


def lifecycle_record(*, version: str = "0.1.0") -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=PLUGIN_ID,
        name=PLUGIN_ID,
        version=version,
        state=PluginLifecycleState.ENABLED,
        source_root="/fixture/plugins",
        manifest_path=MANIFEST_PATH,
        installed_at="2026-07-11T00:00:00.000Z",
        updated_at="2026-07-11T00:00:00.000Z",
    )


def artifact_phase(
    manifest: PluginManifest,
    revision: str,
) -> PluginRuntimeArtifactPhaseResult:
    return PluginRuntimeArtifactPhaseResult.completed(
        plugin_id=PLUGIN_ID,
        manifest_digest=manifest_contract_digest(manifest),
        artifact_paths=manifest.runtime_artifacts,
        runtime_artifact_revision=revision,
    )


def activate_with_service(
    *,
    manifest: PluginManifest,
    runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None = None,
    existing_events: tuple[Event, ...] = (),
    next_event_sequence: int = 1,
    runtime_artifact_phase_valid: bool = True,
):
    lifecycle = lifecycle_record(version=manifest.version)
    candidate = ActivationManifestCandidate(
        plugin_id=PLUGIN_ID,
        manifest_path=MANIFEST_PATH,
        manifest=manifest,
    )
    appender = RecordingEventAppender(next_sequence=next_event_sequence)
    service = PluginActivationService(
        events=appender,
        transactions=NullTransactionManager(),
    )
    result = service.activate(
        plugin_id=PLUGIN_ID,
        read_lifecycle_records=lambda: (lifecycle,),
        activation_candidates=(candidate,),
        source_conflicts=(),
        read_existing_activation_events=lambda: existing_events,
        actor_id="test-user",
        runtime_artifact_phase_result=runtime_artifact_phase_result,
        runtime_artifact_phase_validator=lambda phase: runtime_artifact_phase_valid,
    )
    return result, tuple(appender.events)


def activation_event(
    *,
    sequence: int,
    manifest: PluginManifest,
    revision: object,
) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id="test-user",
        source="kernel.plugins",
        payload={
            "plugin_id": PLUGIN_ID,
            "name": PLUGIN_ID,
            "version": manifest.version,
            "manifest_path": MANIFEST_PATH,
            "manifest_digest": manifest_contract_digest(manifest),
            "runtime_artifact_revision": revision,
        },
        created_at="2026-07-11T00:00:00.000Z",
    )


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def write_plugin_release(
    source_root: Path,
    *,
    version: str,
    artifact_contents: dict[str, bytes],
    declared_paths: tuple[str, ...],
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    plugin_root = source_root / "runtime-artifacts"
    plugin_root.mkdir(parents=True, exist_ok=True)
    for relative_path, content in {**artifact_contents, **(extra_files or {})}.items():
        artifact_path = plugin_root / relative_path
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_bytes(content)
    manifest_path = plugin_root / "plugin.json"
    manifest_path.write_text(
        json.dumps(
            {
                "id": PLUGIN_ID,
                "name": PLUGIN_ID,
                "version": version,
                "type": "provider",
                "entrypoints": {"python": "runtime:register"},
                "runtime_artifacts": list(reversed(declared_paths)),
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return manifest_path


def install_enable(app_home: Path, source_root: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )
    enable_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )


def all_events(app_home: Path) -> tuple[Event, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def activation_events(app_home: Path) -> tuple[Event, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            )
        )


def required_revision(value: str | None) -> str:
    if value is None:
        raise AssertionError("activation did not return a runtime artifact revision")
    return value


if __name__ == "__main__":
    unittest.main()
