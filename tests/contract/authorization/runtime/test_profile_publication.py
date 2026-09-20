"""Release-local profile staging: exact owner, packages and artifact, no authority."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace

from branespace.app.services.extensions.runtime.facets.authorization_profiles import (
    materialize_authorization_profiles,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_STEWARD_PLUGIN_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
)
from tests.support.plugins.catalog import conformance_plugin_directory


class AuthorizationProfilePublicationTests(unittest.TestCase):
    def setUp(self):
        self.path = conformance_plugin_directory("core.connections") / "plugin.json"
        self.manifest = PluginManifest.from_mapping(json.loads(self.path.read_text()))
        self.activated = self.activation(self.manifest)
        self.context = RuntimeRegistrationContext(plugin_id=self.manifest.id)

    def activation(self, manifest):
        return ActivatedPluginManifest(
            manifest.id,
            manifest.name,
            manifest.version,
            str(self.path),
            manifest_contract_digest(manifest),
            manifest,
            "sha256:" + "1" * 64,
        )

    def stage(self):
        self.context.declare_connection_authorization_profile(
            profile=STANDARD_OAUTH_AUTHORIZATION_PROFILE
        )

    def test_fixed_steward_stages_once_and_import_or_empty_stage_publishes_nothing(self):
        self.assertEqual(
            materialize_authorization_profiles(self.activated, context=self.context), ()
        )
        self.stage()
        with self.assertRaises(ValueError):
            self.stage()
        (facet,) = materialize_authorization_profiles(self.activated, context=self.context)
        self.assertEqual(facet.profile, STANDARD_OAUTH_AUTHORIZATION_PROFILE)
        self.assertEqual(facet.activated_manifest_digest, self.activated.manifest_digest)
        self.assertEqual(facet.runtime_artifact_revision, self.activated.runtime_artifact_revision)
        self.assertFalse(self.context.provider_descriptors)

    def test_non_steward_cannot_stage_and_host_rejects_forged_or_duplicate_staging(self):
        outsider = RuntimeRegistrationContext(plugin_id="ai.branespace.integration.fixture")
        with self.assertRaises(ValueError):
            outsider.declare_connection_authorization_profile(
                profile=STANDARD_OAUTH_AUTHORIZATION_PROFILE
            )
        for staged in (
            [STANDARD_OAUTH_AUTHORIZATION_PROFILE] * 2,
            [STANDARD_OAUTH_AUTHORIZATION_PROFILE.payload],
            {"profile": STANDARD_OAUTH_AUTHORIZATION_PROFILE},
        ):
            with self.subTest(staged_type=type(staged).__name__), self.assertRaises(ValueError):
                materialize_authorization_profiles(
                    self.activated,
                    context=SimpleNamespace(
                        plugin_id=OAUTH_STEWARD_PLUGIN_ID, _authorization_profiles=staged
                    ),
                )
        outsider._authorization_profiles.append(STANDARD_OAUTH_AUTHORIZATION_PROFILE)
        with self.assertRaises(ValueError):
            materialize_authorization_profiles(self.activated, context=outsider)

    def test_missing_or_changed_frozen_package_withholds_the_profile(self):
        self.stage()
        for index in range(4):
            data = json.loads(self.path.read_text())
            data["capabilities"]["contracts"].pop(index)
            # Manifest parsing permits declarations with unresolved references;
            # profile publication still requires the whole fixed inventory.
            altered = self.activation(PluginManifest.from_mapping(data))
            with self.subTest(missing=index), self.assertRaises(ValueError):
                materialize_authorization_profiles(altered, context=self.context)
        data = json.loads(self.path.read_text())
        data["capabilities"]["contracts"][1]["semantic_profile"]["document"] += "\nAltered.\n"
        with self.assertRaises(ValueError):
            materialize_authorization_profiles(
                self.activation(PluginManifest.from_mapping(data)), context=self.context
            )

    def test_owner_and_runtime_identity_are_downstream_required_coordinates(self):
        self.stage()
        for changes in (
            {"plugin_id": "ai.branespace.integration.fixture"},
            {"runtime_artifact_revision": None},
            {"manifest_digest": "invalid"},
            {"manifest_digest": "sha256:" + "2" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                materialize_authorization_profiles(
                    replace(self.activated, **changes), context=self.context
                )
        first = materialize_authorization_profiles(self.activated, context=self.context)[0]
        second = materialize_authorization_profiles(
            replace(self.activated, runtime_artifact_revision="sha256:" + "2" * 64),
            context=self.context,
        )[0]
        self.assertNotEqual(first, second)
        self.assertEqual(first.profile.digest, second.profile.digest)
