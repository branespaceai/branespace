"""Real administrative activation of an inert owning-plugin OAuth registration."""

from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
)
from tests.contract.authorization.registrations.test_client_registrations import declaration_payload
from tests.support.extensions.plugin_activation import (
    connection_manifest_data,
    valid_connection_type,
)


def fixture_manifest():
    connection_type = valid_connection_type()
    connection_type["secret_requirements"] = {}
    connection_type["settings_schema"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"endpoint_url": {"type": "string", "maxLength": 2048}},
        "required": ["endpoint_url"],
    }
    data = connection_manifest_data(connection_types=[connection_type])
    data["entrypoints"] = {}
    manifest = PluginManifest.from_mapping(data)
    declaration = {
        **declaration_payload(),
        "declaring_plugin_id": manifest.id,
        "release_coordinate": manifest.version,
        "connection_type_id": connection_type["id"],
        "connection_type_declaration_digest": connection_type_digest(manifest.connection_types[0]),
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "callback_uri": "http://127.0.0.1:8181/api/v1/oauth/callback",
    }
    data["connection_authorization_declarations"] = [declaration]
    return data


class InertRegistrationManifestTests(unittest.TestCase):
    def test_manifest_bounds_reject_before_activation(self):
        for invalid in (
            {},
            [None],
            [{}] * 65,
            [{"text": "x" * 16385}],
            [{"text": "x" * 16300}] * 17,
        ):
            with self.subTest(kind=type(invalid).__name__):
                data = fixture_manifest()
                data["connection_authorization_declarations"] = invalid
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)
