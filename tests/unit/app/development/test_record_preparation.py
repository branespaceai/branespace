from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from branespace.app.services.extensions.management.lifecycle import record_handoff
from branespace.app.services.extensions.management.lifecycle.dtos import (
    PluginActivationCommandResult,
    PluginLifecycleExpectedIdentity,
)
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    RecordPreparationIntent,
    capture_record_preparation_intent,
    execute_record_preparation_intent,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
    manifest_contract_digest,
)
from tests.support.extensions.plugin_activation import plugin_domain_record_manifest


class _SelectedFixture(SimpleNamespace):
    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        from branespace.app.runtime.storage.selection import close_selected_storage

        close_selected_storage(self, error=error)


class RecordPreparationHandoffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = ensure_home(Path(directory.name) / "home")
        self.roots = (Path(directory.name) / "plugins",)
        self.generation = str(uuid4())
        manifest = plugin_domain_record_manifest(
            "ai.branespace.fixture.records", version="0.1.0", schema_max_length=100
        )
        self.request = RecordSchemaRequest(
            manifest.id,
            manifest.version,
            manifest_contract_digest(manifest),
            "sha256:" + "a" * 64,
            manifest.domain_record_types,
        )
        self.failed = PluginActivationCommandResult(
            plugin_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            activated=False,
            already_activated=False,
            event_appended=True,
            manifest_path="/fixture/plugin.json",
            manifest_digest=self.request.manifest_digest,
            runtime_artifact_revision=self.request.runtime_artifact_revision,
            failure_code=ACTIVATION_RECORD_SCHEMA_REQUIRED,
        )
        self.success = replace(self.failed, activated=True, failure_code=None)
        self.binding_bytes = b'{"fixture":"exact selected binding"}\n'
        self.storage_provider = object()
        self.selected = _SelectedFixture(
            binding=SimpleNamespace(to_bytes=lambda: self.binding_bytes),
            conversation_storage=lambda: self.storage_provider,
            close=Mock(),
        )
        self.select = self._patch("select_core_storage", return_value=self.selected)
        self.decision_id, self.history_id = str(uuid4()), str(uuid4())
        self.inspect = self._patch(
            "inspect_web_preparation",
            return_value=(self.request, self.decision_id, self.history_id),
        )
        self.prepare = self._patch("prepare_record_schema_under_maintenance")
        self.activate = self._patch("activate_plugin", return_value=self.success)

    def _patch(self, name, **kwargs):
        patcher = patch.object(record_handoff, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _capture(self, **kwargs):
        arguments = {
            "home": self.home,
            "plugin_source_roots": iter(self.roots),
            "result": self.failed,
            "core_generation_id": self.generation,
            "actor_id": "local.node.operator",
        }
        arguments.update(kwargs)
        return capture_record_preparation_intent(**arguments)

    def _execute(self, intent, custody):
        return execute_record_preparation_intent(
            home=self.home,
            plugin_source_roots=iter(self.roots),
            intent=intent,
            custody=custody,
        )

    def test_capture_pins_exact_failed_attempt_without_preparation(self):
        intent = self._capture()
        self.assertEqual(UUID(intent.request_id).version, 4)
        self.assertEqual(intent.core_generation_id, self.generation)
        self.assertEqual(intent.command_origin, "local.http")
        self.assertEqual(intent.actor_id, "local.node.operator")
        self.assertEqual(intent.plugin_id, self.failed.plugin_id)
        self.assertEqual(intent.version, self.failed.version)
        self.assertEqual(intent.manifest_digest, self.failed.manifest_digest)
        self.assertEqual(intent.runtime_artifact_revision, self.failed.runtime_artifact_revision)
        self.assertEqual(
            intent.storage_binding_digest, hashlib.sha256(self.binding_bytes).hexdigest()
        )
        self.assertEqual(intent.activation_failure_event_id, self.decision_id)
        self.assertEqual(intent.storage_history_id, self.history_id)
        self.inspect.assert_called_once_with(
            home=self.home,
            plugin_source_roots=self.roots,
            selected=self.selected,
            result=self.failed,
            actor_id=intent.actor_id,
        )
        self.prepare.assert_not_called()
        self.activate.assert_not_called()

    def test_capture_requires_only_exact_record_readiness_failure(self):
        for result in (
            self.success,
            replace(self.failed, failure_code="another_failure"),
            replace(self.failed, activated=0),
            SimpleNamespace(**self.failed.__dict__),
        ):
            with self.subTest(result=result), self.assertRaises(RecordSchemaUnavailable):
                self._capture(result=result)
        self.select.assert_not_called()
        self.inspect.assert_not_called()

    def test_capture_rejects_removed_or_changed_candidate(self):
        for request in (
            None,
            replace(self.request, plugin_id="ai.branespace.fixture.changed"),
            replace(self.request, plugin_version="99.0.0"),
            replace(self.request, manifest_digest="sha256:" + "b" * 64),
            replace(self.request, runtime_artifact_revision=None),
        ):
            self.inspect.return_value = request, self.decision_id, self.history_id
            with self.subTest(request=request), self.assertRaises(RecordSchemaUnavailable):
                self._capture()
        self.prepare.assert_not_called()
        self.activate.assert_not_called()

    def test_intent_round_trip_is_closed_and_bounded(self):
        intent = self._capture()
        payload = intent.to_payload()
        self.assertEqual(RecordPreparationIntent.from_payload(payload), intent)
        self.assertEqual(payload["schema"], "branespace.plugin_record_preparation_intent.v2")
        self.assertLess(len(json.dumps(payload).encode()), 4096)
        self.assertEqual(
            set(payload),
            {
                "schema",
                "request_id",
                "core_generation_id",
                "command_origin",
                "actor_id",
                "plugin_id",
                "version",
                "manifest_digest",
                "runtime_artifact_revision",
                "storage_binding_digest",
                "activation_failure_event_id",
                "storage_history_id",
                "monitor_token_digest",
            },
        )
        for candidate in (
            None,
            list(payload.items()),
            {**payload, "home": str(self.home)},
            {key: value for key, value in payload.items() if key != "actor_id"},
            {**payload, "schema": "unknown"},
        ):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                RecordPreparationIntent.from_payload(candidate)

    def test_intent_rejects_noncanonical_or_widened_identity(self):
        intent = self._capture()

        class StringSubclass(str):
            pass

        invalid = {
            "storage_history_id": ["", 1],
            "activation_failure_event_id": ["bad", None],
            "monitor_token_digest": ["", False, "aa" * 33],
            "request_id": [str(UUID(int=0)), intent.request_id.upper(), uuid4(), False],
            "core_generation_id": ["not-a-uuid", " " + self.generation, None],
            "command_origin": ["local.cli", "local.http ", StringSubclass("local.http")],
            "actor_id": ["", " padded", "a\nb", "a" * 129, "a\ud800", None, 123],
            "plugin_id": ["bad id", "../plugin", "a" * 129, False],
            "version": ["1.0", "1.0.0 ", "1" * 129, 1],
            "manifest_digest": ["a" * 64, "sha256:" + "A" * 64, None],
            "runtime_artifact_revision": ["bad", False, StringSubclass("sha256:" + "a" * 64)],
            "storage_binding_digest": ["sha256:" + "a" * 64, "a" * 63, "A" * 64, False],
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    RecordPreparationIntent.from_payload({**intent.to_payload(), field: value})
        self.assertIsNone(replace(intent, runtime_artifact_revision=None).runtime_artifact_revision)

    def test_execute_preserves_http_authority_and_shared_activation_identity(self):
        intent = self._capture()
        operations = Mock()
        operations.attach_mock(self.prepare, "prepare")
        operations.attach_mock(self.activate, "activate")
        with personal_storage_maintenance(self.home) as custody:
            self.assertIs(self._execute(intent, custody), self.success)
            self.prepare.assert_called_once_with(
                home=self.home,
                plugin_id=intent.plugin_id,
                plugin_source_roots=self.roots,
                custody=custody,
                selected_storage=self.selected,
                expected_intent=intent,
                progress=None,
                explicit_resume=False,
            )
        self.activate.assert_called_once_with(
            home=self.home,
            plugin_id=intent.plugin_id,
            plugin_source_roots=self.roots,
            command_origin="local.http",
            actor_id=intent.actor_id,
            expected_identity=PluginLifecycleExpectedIdentity(
                source_version=intent.version,
                source_manifest_digest=intent.manifest_digest,
                lifecycle_version=intent.version,
                lifecycle_state="enabled",
            ),
            storage_provider=self.storage_provider,
        )
        self.assertEqual([call[0] for call in operations.mock_calls], ["prepare", "activate"])

    def test_explicit_resume_requires_the_original_user_approval(self):
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )

        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "original approved"),
        ):
            prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=self.request.plugin_id,
                plugin_source_roots=self.roots,
                custody=custody,
                explicit_resume=True,
            )

    def test_execute_requires_live_exact_home_maintenance_before_reading_storage(self):
        intent = self._capture()
        self.select.reset_mock()
        with personal_storage_maintenance(self.home) as expired:
            pass
        other_home = ensure_home(self.home.parent / "other")
        with (
            personal_storage_maintenance(other_home) as wrong_home,
            personal_storage_runtime(self.home) as runtime,
        ):
            for custody in (None, object(), expired, wrong_home, runtime):
                with self.subTest(custody=custody), self.assertRaises(CoreStorageUnavailable):
                    self._execute(intent, custody)
        self.select.assert_not_called()
        self.prepare.assert_not_called()
        self.activate.assert_not_called()

    def test_execute_rejects_changed_binding_before_inspection_or_effects(self):
        intent = self._capture()
        self.inspect.reset_mock()
        self.binding_bytes += b" "
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "database changed"),
        ):
            self._execute(intent, custody)
        self.inspect.assert_not_called()
        self.prepare.assert_not_called()
        self.activate.assert_not_called()

    def test_only_the_exact_rederived_request_matches_the_preparation_intent(self):
        intent = self._capture()
        self.assertTrue(intent.matches_request(self.request))
        for request in (
            None,
            replace(self.request, plugin_id="ai.branespace.fixture.changed"),
            replace(self.request, plugin_version="99.0.0"),
            replace(self.request, manifest_digest="sha256:" + "b" * 64),
            replace(self.request, runtime_artifact_revision=None),
        ):
            with self.subTest(request=request):
                self.assertFalse(intent.matches_request(request))

    def test_uncertain_preparation_is_not_retried_or_followed_by_activation(self):
        intent = self._capture()
        self.prepare.side_effect = RecordSchemaUnavailable("Unsettled preparation.")
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "Unsettled"),
        ):
            self._execute(intent, custody)
        self.prepare.assert_called_once()
        self.activate.assert_not_called()

    def test_binding_is_rechecked_after_preparation_before_activation(self):
        intent = self._capture()
        self.prepare.side_effect = lambda **_kwargs: setattr(self, "binding_bytes", b"changed")
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "database changed"),
        ):
            self._execute(intent, custody)
        self.prepare.assert_called_once()
        self.activate.assert_not_called()

    def test_failed_activation_does_not_report_completion_or_retry(self):
        intent = self._capture()
        self.activate.return_value = self.failed
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "could not be activated"),
        ):
            self._execute(intent, custody)
        self.prepare.assert_called_once()
        self.activate.assert_called_once()

    def test_uncertain_activation_is_not_retried(self):
        intent = self._capture()
        self.activate.side_effect = RecordSchemaUnavailable("Unsettled activation.")
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaisesRegex(RecordSchemaUnavailable, "Unsettled"),
        ):
            self._execute(intent, custody)
        self.prepare.assert_called_once()
        self.activate.assert_called_once()
