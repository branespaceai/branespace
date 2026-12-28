"""Saved catalog reads use a published release with fresh canonical eligibility."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.connections.catalog import authority as authority_owner
from branespace.app.services.governance.connections.catalog import (
    participants as participants_owner,
)
from tests.support.connections.fixtures import last_event_sequence

from . import test_catalog_caller_runtime as fixture


class PublishedCatalogCurrentnessTests(unittest.TestCase):
    setUp = fixture.CatalogCallerRuntimeTests.setUp
    derive = fixture.CatalogCallerRuntimeTests.derive
    require_current = fixture.CatalogCallerRuntimeTests.require_current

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
