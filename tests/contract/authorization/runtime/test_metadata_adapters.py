"""Pure descriptor commitments and exact release-local adapter publication."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace

from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    materialize_authorization_metadata_adapters,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.plugin_api.contracts import connection_authorization_oauth_v1 as api
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from tests.contract.authorization.protocol.test_oauth_contracts import frozen
from tests.support.plugins.catalog import conformance_plugin_directory

PLUGIN = "ai.branespace.integration.mcp"


def adapter_fields():
    return {
        "adapter_id": PLUGIN + ".oauth.public_metadata",
        "adapter_plugin_id": PLUGIN,
        "connection_type_owner_plugin_id": PLUGIN,
        "connection_type_id": PLUGIN + ".oauth",
        "connection_type_declaration_digest": "sha256:cdb8e236a1e3c0d6f78bd1077beabddcd835d50a1c5e9b67033391ac5bdea3ac",
        "authorization_profile_id": api.OAUTH_AUTHORIZATION_PROFILE_ID,
        "authorization_profile_digest": api.STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "membrane_id": api.OAUTH_PUBLIC_METADATA_MEMBRANE_ID,
        "membrane_revision": api.OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION,
        "request_schema_digest": api.OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
        "result_schema_digest": api.OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
        "runtime_contribution_id": PLUGIN + ".oauth.public_metadata.runtime",
    }


def adapter(**changes):
    fields = adapter_fields() | changes
    return api.OAuthPublicMetadataAdapter(
        {
            "schema_id": api.OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID,
            "schema_version": 1,
            **fields,
            "runtime_contribution_digest": api.oauth_metadata_runtime_contribution_digest(fields),
        }
    )


def normalizer(request):
    return api.OAuthPublicMetadataResult(
        dict(request.payload, schema_id=api.OAuthPublicMetadataResult.SCHEMA_ID)
    )


class MetadataAdapterContractTests(unittest.TestCase):
    def test_recorded_schema_pair_is_readable_but_cannot_become_a_current_runtime_facet(self):
        old = adapter(
            request_schema_digest="sha256:5e8167d5d65617204844bb1e3bd0964a3b517a0ac50cc58590f734849238379b",
            result_schema_digest="sha256:f78511f80b6b314f02b7833334bdd8640f813bb7d01abe3cbb2714e4751daac6",
        )
        self.assertEqual(api.OAuthPublicMetadataAdapter(old.payload), old)
        context = RuntimeRegistrationContext(plugin_id=PLUGIN)
        context.declare_oauth_public_metadata_adapter(descriptor=old, normalizer=normalizer)
        with self.assertRaises(ValueError):
            self.materialize(context)

    def test_schema_membrane_and_descriptor_commitments_match_the_frozen_companion(self):
        expected = frozen("Frozen public metadata adapter descriptors")
        for role, schema in (
            ("request", api.OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA),
            ("result", api.OAUTH_PUBLIC_METADATA_RESULT_SCHEMA),
        ):
            self.assertEqual(to_json_compatible(schema), expected[role + "_schema"])
            self.assertEqual(
                value_digest(schema["schema_id"] + ".schema.v1", schema),
                expected[role + "_schema_digest"],
            )
        self.assertEqual(
            to_json_compatible(api.OAUTH_PUBLIC_METADATA_MEMBRANE), expected["membrane"]
        )
        self.assertEqual(api.OAUTH_PUBLIC_METADATA_MEMBRANE_DIGEST, expected["membrane_digest"])
        self.assertEqual(sorted(adapter().payload), expected["descriptor_fields"])
        self.assertEqual(adapter().digest, expected["example_descriptor_digest"])
        self.assertEqual(
            adapter().payload["runtime_contribution_digest"],
            expected["example_runtime_contribution_digest"],
        )

    def test_descriptor_is_closed_immutable_exact_and_acyclic(self):
        selected = adapter()
        value = to_json_compatible(selected.payload)
        for change in (
            {"secret_ref": "forbidden"},
            {"normalizer": "not metadata"},
            {"runtime_contribution_digest": "sha256:" + "a" * 64},
            {"membrane_revision": True},
            {"schema_version": True},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValueError):
                api.OAuthPublicMetadataAdapter(value | change)
        for change in (
            {"connection_type_id": "*"},
            {"membrane_revision": 2},
            {"authorization_profile_digest": "sha256:" + "a" * 64},
            {"request_schema_digest": "sha256:" + "a" * 64},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValueError):
                adapter(**change)
        with self.assertRaises(TypeError):
            selected.payload["adapter_id"] = "changed"
        with self.assertRaises(ValueError):
            api.oauth_metadata_runtime_contribution_digest(value)

    def activation(self, manifest=None):
        path = conformance_plugin_directory("integration.mcp") / "plugin.json"
        manifest = (
            PluginManifest.from_mapping(json.loads(path.read_text()))
            if manifest is None
            else manifest
        )
        return ActivatedPluginManifest(
            manifest.id,
            manifest.name,
            manifest.version,
            str(path),
            manifest_contract_digest(manifest),
            manifest,
            "sha256:" + "1" * 64,
        )

    def materialize(self, context, activated=None, *, known=True):
        return materialize_authorization_metadata_adapters(
            self.activation() if activated is None else activated,
            context=context,
            provenance=SimpleNamespace(
                contains_callable=lambda value: known and value is normalizer
            ),
            retain=lambda value: value,
        )

    def test_one_exact_descriptor_and_callable_stage_atomically_without_capabilities(self):
        context = RuntimeRegistrationContext(plugin_id=PLUGIN)
        self.assertEqual(self.materialize(context), ())
        context.declare_oauth_public_metadata_adapter(descriptor=adapter(), normalizer=normalizer)
        (facet,) = self.materialize(context)
        self.assertEqual(facet.descriptor, adapter())
        self.assertIs(facet._normalizer, normalizer)
        self.assertFalse(context.provider_descriptors)
        with self.assertRaises(ValueError):
            context.declare_oauth_public_metadata_adapter(
                descriptor=adapter(), normalizer=normalizer
            )
        with self.assertRaises(ValueError):
            self.materialize(context, known=False)
        changed = self.materialize(
            context, replace(self.activation(), runtime_artifact_revision="sha256:" + "2" * 64)
        )[0]
        self.assertNotEqual(facet, changed)
        self.assertEqual(facet.descriptor.digest, changed.descriptor.digest)

    def test_missing_callable_wrong_owner_and_forged_duplicate_stage_reject(self):
        for contributions in ([adapter()], [(adapter(), None)], [(adapter(), normalizer)] * 2):
            with self.subTest(length=len(contributions)), self.assertRaises(ValueError):
                self.materialize(
                    SimpleNamespace(
                        plugin_id=PLUGIN, _authorization_metadata_adapters=contributions
                    )
                )
        context = RuntimeRegistrationContext(plugin_id="ai.fixture.outsider")
        with self.assertRaises(ValueError):
            context.declare_oauth_public_metadata_adapter(
                descriptor=adapter(), normalizer=normalizer
            )
        context = RuntimeRegistrationContext(plugin_id=PLUGIN)
        for invalid in (lambda: None, lambda request, context: None, lambda request=None: None):
            with self.assertRaises(ValueError):
                context.declare_oauth_public_metadata_adapter(
                    descriptor=adapter(), normalizer=invalid
                )

        async def asynchronous(request):
            return request

        with self.assertRaises(ValueError):
            context.declare_oauth_public_metadata_adapter(
                descriptor=adapter(), normalizer=asynchronous
            )

    def test_changed_same_owner_type_or_manifest_cannot_publish(self):
        context = RuntimeRegistrationContext(plugin_id=PLUGIN)
        context.declare_oauth_public_metadata_adapter(descriptor=adapter(), normalizer=normalizer)
        activated = self.activation()
        for changes in (
            {"plugin_id": "ai.fixture.other"},
            {"manifest_digest": "sha256:" + "2" * 64},
            {"runtime_artifact_revision": None},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                self.materialize(context, replace(activated, **changes))
        data = json.loads(
            (conformance_plugin_directory("integration.mcp") / "plugin.json").read_text()
        )
        data["connection_types"][0]["settings_schema"]["properties"]["endpoint"]["maxLength"] = 2047
        with self.assertRaises(ValueError):
            self.materialize(context, self.activation(PluginManifest.from_mapping(data)))
