import json
import os
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.managed_service.composition import _require_private_key
from branespace.app.runtime.managed_service.configuration import (
    ManagedServiceConfigurationError,
    load_service_configuration,
)


def configuration_payload():
    return {
        "schema_id": "branespace.managed_service.v1",
        "profile": "managed-core.model-only.v1",
        "public_origin": "https://core.example.test:8443",
        "bind_host": "127.0.0.1",
        "bind_port": 8443,
        "certificate_file": "/private/tmp/service.pem",
        "private_key_file": "/private/tmp/service.key",
        "issuer": {
            "context_id": "company",
            "issuer": "https://id.example.test",
            "discovery_url": "https://id.example.test/.well-known/openid-configuration",
            "client_id": "branespace-native",
            "redirect_uri": "http://127.0.0.1:49152/callback",
            "signing_algorithm": "ES256",
            "resource": "https://core.example.test:8443/api",
        },
    }


class ManagedServiceConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "service.json"

    def publish(self, value):
        self.path.write_text(json.dumps(value))
        self.path.chmod(0o600)

    def test_private_policy_loads_without_network_or_credentials(self):
        self.publish(configuration_payload())
        configuration = load_service_configuration(self.path)
        self.assertEqual(configuration.issuer.oidc().proof_max_age_seconds, 300)
        self.assertFalse(configuration.issuer.oidc().allow_insecure_loopback)
        self.assertIsNone(configuration.execution)

    def test_rejects_credential_fields_duplicate_fields_and_foreign_resource_without_echo(self):
        canary = "private-configuration-canary"
        value = configuration_payload()
        value["password"] = canary
        self.publish(value)
        with self.assertRaises(ManagedServiceConfigurationError) as rejected:
            load_service_configuration(self.path)
        self.assertNotIn(canary, str(rejected.exception))
        raw = json.dumps(configuration_payload())
        self.path.write_text(raw[:-1] + ', "bind_port": 8443}')
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)
        value = configuration_payload()
        value["issuer"]["resource"] = "https://other.example.test/api"
        self.publish(value)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)

    def test_fifo_symlink_hardlink_and_public_policy_are_denied(self):
        os.mkfifo(self.path, 0o600)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)
        self.path.unlink()
        self.publish(configuration_payload())
        link = self.root / "linked.json"
        link.symlink_to(self.path)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(link)
        link.unlink()
        os.link(self.path, link)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)
        link.unlink()
        self.path.chmod(0o644)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)

    def test_plaintext_identity_or_service_and_ambient_listener_are_denied(self):
        for field, value in (
            ("public_origin", "http://127.0.0.1:8443"),
            ("public_origin", "https://core.example.test:8443/"),
            ("bind_host", "localhost"),
            ("bind_port", True),
        ):
            with self.subTest(field=field, value=value):
                payload = configuration_payload()
                payload[field] = value
                self.publish(payload)
                with self.assertRaises(ManagedServiceConfigurationError):
                    load_service_configuration(self.path)
        payload = configuration_payload()
        payload["issuer"]["issuer"] = "http://127.0.0.1:3000"
        self.publish(payload)
        with self.assertRaises(ManagedServiceConfigurationError):
            load_service_configuration(self.path)

    def test_private_key_custody_precedes_service_admission(self):
        key = self.root / "key.pem"
        key.write_bytes(b"synthetic private key")
        key.chmod(0o644)
        with self.assertRaises(ManagedServiceConfigurationError):
            _require_private_key(key)
        key.chmod(0o600)
        _require_private_key(key)
        key.chmod(0o400)
        _require_private_key(key)
