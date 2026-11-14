"""Saved catalog reads use a published release with fresh canonical eligibility."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.connections.catalog import authority as authority_owner
from branespace.app.services.governance.connections.catalog import client_options as options_owner
from branespace.app.services.governance.connections.catalog import (
    participants as participants_owner,
)
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    _CatalogRuntimeObservation,
)
from branespace.app.services.governance.connections.lifecycle import contract_resolution
from tests.support.connections.fixtures import last_event_sequence

from . import test_catalog_caller_runtime as fixture


class PublishedCatalogCurrentnessTests(unittest.TestCase):
    setUp = fixture.CatalogCallerRuntimeTests.setUp
    derive = fixture.CatalogCallerRuntimeTests.derive
    require_current = fixture.CatalogCallerRuntimeTests.require_current

    def forbid_source_loading(self):
        from contextlib import ExitStack

        stack = ExitStack()
        self.addCleanup(stack.close)
        for owner, names in (
            (participants_owner, ("load_plugin_runtime_providers", "discover_source_plugins")),
            (options_owner, ("load_plugin_runtime_providers", "discover_source_plugins")),
            (
                contract_resolution,
                ("discover_source_plugins", "discover_activation_manifest_candidates"),
            ),
        ):
            for name in names:
                stack.enter_context(
                    patch.object(
                        owner, name, side_effect=AssertionError("Published read loaded source")
                    )
                )
        return stack

    def test_repeated_saved_metadata_reads_do_not_reload_source_or_caller(self):
        before = last_event_sequence(self.f.home)
        expected = self.derive()
        identity = str(uuid4())
        capture = self.f.authority._options._capture(identity, **self.f.query)
        with (
            self.forbid_source_loading(),
            patch.object(
                type(self.f.runtime),
                "_published_source_discovery",
                new_callable=PropertyMock,
                side_effect=AssertionError("Repeated full published source materialization"),
            ),
            patch.object(
                type(self.f.runtime),
                "_published_activation_candidates",
                new_callable=PropertyMock,
                side_effect=AssertionError("Repeated full activation materialization"),
            ),
        ):
            for _ in range(3):
                self.assertEqual(
                    self.f.authority._options._capture(identity, **self.f.query), capture
                )
                self.assertEqual(self.derive(), expected)
                self.require_current()
        self.assertEqual(last_event_sequence(self.f.home), before)
        self.assertEqual(expected[:2], (self.requirement.authority, self.requirement.grant))

    def test_raw_source_edit_preserves_saved_read_but_explicit_comparison_reloads(self):
        generation = self.f.mounted.loading_result
        owner = authority_owner.CATALOG_CALLER
        record = next(
            record
            for record in generation._published_source_discovery.records
            if record.manifest.id == owner
        )
        path = Path(record.manifest_path)
        original = path.read_bytes()
        before = last_event_sequence(self.f.home)
        try:
            path.write_text(json.dumps(json.loads(original) | {"name": "Unpublished source edit"}))
            with self.forbid_source_loading():
                self.require_current()
                self.assertEqual(
                    self.derive()[:2], (self.requirement.authority, self.requirement.grant)
                )
            observation = _CatalogRuntimeObservation(
                home=self.f.home, roots=self.f.roots, mounted=self.f.mounted
            )
            try:
                selection = self.requirement.selection
                with self.assertRaises(ValueError):
                    self.f.authority._derive(
                        **self.f.query,
                        remote_client_options_snapshot_id=selection.remote_client_options_snapshot_id,
                        option_id=selection.option_id,
                        _runtime_observation=observation,
                    )
            finally:
                observation.close()
        finally:
            path.write_bytes(original)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def assert_disable_changeback_stays_invalid(self, plugin_id):
        self.require_current()
        arguments = {
            "home": self.f.home,
            "plugin_source_roots": self.f.roots,
            "plugin_id": plugin_id,
            "command_origin": "local.cli",
        }
        disable_plugin(**arguments)
        with self.forbid_source_loading():
            with self.assertRaises(ValueError):
                self.derive()
            with self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable):
                self.require_current()
        enable_plugin(**arguments)
        before = last_event_sequence(self.f.home)
        with self.forbid_source_loading():
            with self.assertRaises(ValueError):
                self.derive()
            with self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable):
                self.require_current()
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_providerless_caller_disable_and_changeback_invalidates_published_read(self):
        self.assertFalse(
            next(
                item.manifest
                for item in self.f.runtime._published_source_discovery.records
                if item.manifest.id == authority_owner.CATALOG_CALLER
            ).entrypoints
        )
        self.assert_disable_changeback_stays_invalid(authority_owner.CATALOG_CALLER)

    def test_selected_client_disable_and_changeback_invalidates_published_read(self):
        self.assert_disable_changeback_stays_invalid(
            self.requirement.selection.client_binding.payload["provider_plugin_id"]
        )

    def test_loading_result_without_publication_retains_late_fresh_caller_validation(self):
        generation = self.requirement.generation
        before = last_event_sequence(self.f.home)
        with (
            fixture._legacy_loading_result(generation),
            patch.object(
                participants_owner,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as loaded,
            patch.object(
                participants_owner,
                "discover_source_plugins",
                wraps=participants_owner.discover_source_plugins,
            ) as discovered,
        ):
            result = self.f.authority._derive_authority(
                self.requirement.selection, generation, admission=False
            )
        self.assertEqual(result[:2], (self.requirement.authority, self.requirement.grant))
        loaded.assert_called_once_with(
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            included_plugin_ids=(authority_owner.CATALOG_CALLER,),
            storage_provider=self.f.authority._provider,
        )
        self.assertEqual(discovered.call_count, 1)
        self.assertEqual(last_event_sequence(self.f.home), before)
