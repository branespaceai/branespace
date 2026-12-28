from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle import record_handoff
from branespace.app.services.extensions.management.lifecycle.dtos import (
    PluginActivationCommandResult,
)
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    capture_record_preparation_intent,
    execute_record_preparation_intent,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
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
