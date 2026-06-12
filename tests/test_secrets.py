from __future__ import annotations

import unittest

from branespace.bootstrap.adapters.secrets.empty import EmptySecretVault
from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError, is_secret_key
from branespace.kernel.services.secrets.service import SecretService


class SecretRefTests(unittest.TestCase):
    def test_parse_local_secret_ref(self) -> None:
        secret_ref = SecretRef.parse("local:openai-api-key")

        self.assertEqual(secret_ref.namespace, "local")
        self.assertEqual(secret_ref.name, "openai-api-key")
        self.assertEqual(str(secret_ref), "local:openai-api-key")
        self.assertEqual(secret_ref.to_settings_value(), {"secret_ref": "local:openai-api-key"})

    def test_parse_rejects_malformed_refs(self) -> None:
        for value in (
            "",
            "local",
            "local:",
            ":openai-api-key",
            " local:key",
            "local:api key",
            "local:openai:api-key",
        ):
            with self.subTest(value=value), self.assertRaises(SecretRefValidationError):
                SecretRef.parse(value)

    def test_from_settings_value_requires_exact_secret_ref_object(self) -> None:
        secret_ref = SecretRef.from_settings_value({"secret_ref": "local:openai-api-key"})

        self.assertEqual(secret_ref, SecretRef(namespace="local", name="openai-api-key"))

        for value in (
            {},
            {"secret_ref": ""},
            {"secret_ref": "local:"},
            {"secret_ref": "local:openai-api-key", "extra": True},
            "local:openai-api-key",
        ):
            with self.subTest(value=value), self.assertRaises(SecretRefValidationError):
                SecretRef.from_settings_value(value)

    def test_secret_key_detection_rejects_only_explicit_credential_names(self) -> None:
        rejected_keys = (
            "api_key",
            "apikey",
            "password",
            "secret",
            "token",
            "access_token",
            "refresh_token",
            "id_token",
            "client_secret",
            "credential",
        )
        allowed_keys = (
            "token_budget",
            "tokens_used",
            "max_tokens",
            "credentialed_profile",
            "secretary_contact",
        )

        for key in rejected_keys:
            with self.subTest(key=key):
                self.assertTrue(is_secret_key(key))

        for key in allowed_keys:
            with self.subTest(key=key):
                self.assertFalse(is_secret_key(key))


class SecretServiceTests(unittest.TestCase):
    def test_empty_vault_stub_never_reports_secret_presence(self) -> None:
        service = SecretService(vault=EmptySecretVault())

        self.assertFalse(service.has_secret("local:openai-api-key"))
        self.assertFalse(service.has_secret({"secret_ref": "local:openai-api-key"}))

    def test_service_rejects_malformed_ref_before_consulting_vault(self) -> None:
        vault = CountingSecretVault()
        service = SecretService(vault=vault)

        with self.assertRaises(SecretRefValidationError):
            service.has_secret({"secret_ref": "local:"})

        self.assertEqual(vault.calls, 0)


class CountingSecretVault:
    def __init__(self) -> None:
        self.calls = 0

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls += 1
        return False


if __name__ == "__main__":
    unittest.main()
