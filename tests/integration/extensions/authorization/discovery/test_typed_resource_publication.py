"""One real staged typed provider and closed compatibility/ancestry rejection cases."""

from __future__ import annotations

import copy
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime.facets.authorization_resources import (
    materialize_authorization_resources,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
    OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistrationDeclaration,
    OAuthProtectedResourceCompatibility,
)
from tests.contract.authorization.registrations.test_client_registrations import declaration_payload
from tests.contract.extensions.catalogs.manifests.test_plugin_connection_types_manifest import (
    valid_connection_type,
)
from tests.support.extensions import contract_sidecars as fixture


def typed_fixture_data(contract_digest):
    data = fixture.provider_manifest_data(
        plugin_id=fixture.PROVIDER_PLUGIN_ID,
        include_contract_reference=True,
        contract_digest=contract_digest,
        runtime_artifacts=("runtime.py",),
        entrypoint="runtime:register",
    )
    connection_type = valid_connection_type()
    connection_type.update(
        {
            "id": fixture.PROVIDER_PLUGIN_ID + ".connection",
            "secret_requirements": {},
            "settings_schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"endpoint_url": {"type": "string", "maxLength": 2048}},
                "required": ["endpoint_url"],
            },
        }
    )
    data["connection_types"] = [connection_type]
    manifest = PluginManifest.from_mapping(data)
    registration = {
        **declaration_payload(),
        "declaring_plugin_id": manifest.id,
        "release_coordinate": manifest.version,
        "declaration_id": manifest.id + ".client",
        "connection_type_id": connection_type["id"],
        "connection_type_declaration_digest": connection_type_digest(manifest.connection_types[0]),
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "callback_uri": "http://127.0.0.1:8765/api/v1/oauth/callback",
    }
    data["connection_authorization_declarations"] = [registration]
    descriptor = OAuthProtectedResourceCompatibility(
        {
            "schema_id": OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
            "schema_version": 1,
            "compatibility_id": manifest.id + ".protected_resource",
            "provider_id": fixture.PROVIDER_ID,
            "capability_name": fixture.CAPABILITY_NAME,
            "contract_steward_plugin_id": fixture.STEWARD_PLUGIN_ID,
            "contract_id": fixture.CONTRACT_ID,
            "contract_digest": contract_digest,
            **{
                name: registration[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "endpoint_setting_field",
                )
            },
            "client_registration_declaration_id": registration["declaration_id"],
            "client_registration_declaration_digest": OAuthClientRegistrationDeclaration(
                registration
            ).digest,
            "context_protocol_digest": OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
            "network_policy_digest": OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
        }
    )
    return data, descriptor


class TypedResourcePublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-typed-oauth-compatibility-")
        cls.addClassCleanup(temporary.cleanup)
        cls.fixture = fixture.RuntimeFixture(Path(temporary.name).resolve())
        cls.data, cls.descriptor = typed_fixture_data(cls.fixture.contract_digest)
        source = fixture.valid_runtime_source(cls.fixture.contract_digest).replace(
            "def handle(request):",
            "def handle(request, context):",
        ) + (
            "\nfrom branespace.plugin_api.contracts.connection_authorization_oauth_v1 "
            "import OAuthProtectedResourceCompatibility\n"
            "_base_register = register\n"
            "def register(context):\n"
            "    _base_register(context)\n"
            "    context.declare_oauth_protected_resource_compatibility("
            f"descriptor=OAuthProtectedResourceCompatibility({dict(cls.descriptor.payload)!r}))\n"
        )
        with patch.object(fixture, "provider_manifest_data", return_value=cls.data):
            cls.installed = cls.fixture.install_provider(runtime_source=source)
        with patch("socket.getaddrinfo", side_effect=AssertionError("runtime publication did DNS")):
            cls.runtime = cls.fixture.load()
        cls.activated = ActivatedPluginManifest(
            cls.installed.plugin_id,
            cls.installed.manifest.name,
            cls.installed.manifest.version,
            str(cls.installed.manifest_path),
            manifest_contract_digest(cls.installed.manifest),
            cls.installed.manifest,
            cls.installed.runtime_artifact_revision,
        )

    def setUp(self):
        self.context = RuntimeRegistrationContext(plugin_id=self.installed.plugin_id)
        self.context.declare_oauth_protected_resource_compatibility(descriptor=self.descriptor)

    def publish(
        self, *, activated=None, context=None, providers=None, handlers=None, sidecars=None
    ):
        return materialize_authorization_resources(
            self.activated if activated is None else activated,
            context=self.context if context is None else context,
            providers=self.runtime.active_capabilities.descriptors()
            if providers is None
            else providers,
            handlers=self.runtime.provider_handlers if handlers is None else handlers,
            sidecars=self.runtime.provider_contract_sidecars if sidecars is None else sidecars,
        )

    def test_real_runtime_publishes_the_exact_inert_facet_without_effects(self):
        self.assertEqual(len(self.runtime.authorization_resources), 1, self.runtime.plugin_results)
        (result,) = self.runtime.authorization_resources
        self.assertEqual(result.descriptor, self.descriptor)
        self.assertEqual(result.plugin_id, self.installed.plugin_id)
        self.assertEqual(result.runtime_artifact_revision, self.installed.runtime_artifact_revision)
        self.assertEqual((result,), self.publish())
        self.assertNotEqual(result.digest, self.descriptor.digest)
        self.assertEqual(
            self.publish(
                context=RuntimeRegistrationContext(
                    plugin_id=self.installed.plugin_id,
                )
            ),
            (),
        )

    def test_closed_fixed_protocol_rejects_unknown_fields_and_changed_commitments(self):
        for change in (
            {"schema_version": True},
            {"extra": True},
            {"network_policy_digest": "sha256:" + "f" * 64},
            {"context_protocol_digest": "sha256:" + "f" * 64},
            {"authorization_profile_digest": "sha256:" + "f" * 64},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValueError):
                OAuthProtectedResourceCompatibility(dict(self.descriptor.payload) | change)
        with self.assertRaises(TypeError):
            self.descriptor.payload["provider_id"] = "changed"

    def test_missing_stale_or_duplicate_local_ancestry_withholds_compatibility(self):
        for arguments in (
            {"providers": ()},
            {"handlers": ()},
            {
                "handlers": tuple(
                    replace(h, handler=lambda request: {}) for h in self.runtime.provider_handlers
                )
            },
            {"sidecars": ()},
            {"sidecars": self.runtime.provider_contract_sidecars * 2},
            {"activated": replace(self.activated, runtime_artifact_revision="sha256:" + "f" * 64)},
            {"context": RuntimeRegistrationContext(plugin_id="fixture.other")},
        ):
            if "context" in arguments:
                arguments["context"].declare_oauth_protected_resource_compatibility(
                    descriptor=self.descriptor
                )
            with self.subTest(arguments=tuple(arguments)), self.assertRaises(ValueError):
                self.publish(**arguments)
        with self.assertRaises(ValueError):
            self.context.declare_oauth_protected_resource_compatibility(descriptor=self.descriptor)
        self.context._authorization_resources.append(self.descriptor)
        with self.assertRaises(ValueError):
            self.publish()

    def test_registration_or_provided_contract_drift_withholds_all_staged_facets(self):
        for field in ("connection_authorization_declarations", "capabilities"):
            data = copy.deepcopy(self.data)
            if field == "capabilities":
                data[field]["provides"][0]["contract_references"] = []
            else:
                data[field][0]["client_id"] = "changed-public-client"
            manifest = PluginManifest.from_mapping(data)
            changed = replace(
                self.activated,
                manifest=manifest,
                manifest_digest=manifest_contract_digest(manifest),
            )
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.publish(activated=changed)
