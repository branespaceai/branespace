from __future__ import annotations

import unittest

from branespace.bootstrap.adapters.secrets.empty import EmptySecretVault
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretRefValidationError,
    SecretValueValidationError,
    is_secret_key,
    validate_no_raw_secret_values,
)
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

    def test_secret_key_detection_normalizes_common_names_and_provider_suffixes(
        self,
    ) -> None:
        rejected_keys = (
            "api_key",
            "api_keys",
            "apikey",
            "apikeys",
            "password",
            "passwords",
            "secret",
            "token",
            "access_token",
            "access_tokens",
            "refresh_token",
            "refresh_tokens",
            "id_token",
            "id_tokens",
            "client_secret",
            "client_secrets",
            "credential",
            "credentials",
            "cookie",
            "cookies",
            "secrets",
            "tokens",
            "max_tokens",
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "openai_tokens",
            "openai_api_key",
            "openaiApiKey",
            "OPENAI-API-KEY",
            "providerAuthorization",
            "providerAuthorizations",
            "providerBearerTokens",
            "providerOauthTokens",
            "signingPrivateKeys",
            "signing_private_key",
            "browserSessionCookie",
            "OpenAIAPIKey",
            "OPENAIAPIKEYS",
            "PROVIDERPASSWORD",
            "PROVIDERCREDENTIALS",
            "BROWSERCOOKIES",
        )
        allowed_keys = (
            "secret_ref",
            "secret_refs",
            "token_budget",
            "tokens_used",
            "credentialed_profile",
            "secretary_contact",
        )

        for key in rejected_keys:
            with self.subTest(key=key):
                self.assertTrue(is_secret_key(key))

        for key in allowed_keys:
            with self.subTest(key=key):
                self.assertFalse(is_secret_key(key))

    def test_recursive_secret_fields_require_secret_references(self) -> None:
        for key in (
            "openai_api_key",
            "openaiApiKey",
            "authorization",
            "private_key",
            "sessionCookie",
            "providerCredentials",
            "browserCookies",
            "SecretRef",
            "secret-ref",
        ):
            with self.subTest(key=key), self.assertRaises(SecretValueValidationError):
                validate_no_raw_secret_values(
                    {"outer": [{"provider": {key: "raw-credential-material"}}]}
                )

    def test_recursive_secret_references_and_benign_token_fields_are_allowed(self) -> None:
        validate_no_raw_secret_values(
            {
                "providers": [
                    {
                        "openaiApiKey": {
                            "secret_ref": "local:openai-api-key",
                        }
                    }
                ],
                "secret_refs": {
                    "api_key": "local:openai-api-key",
                },
                "limits": {
                    "token_budget": 4096,
                    "max_tokens": 512,
                },
                "metrics": {
                    "tokens": 42,
                    "max_tokens": 512,
                    "input_tokens": 12,
                    "output_tokens": 8,
                    "total_tokens": 20,
                    "openai_tokens": 20,
                    "allow_cookies": False,
                    "has_credentials": False,
                    "available_secrets": 0,
                },
            }
        )

    def test_secret_named_metadata_exceptions_do_not_allow_string_material(self) -> None:
        for key in (
            "tokens",
            "max_tokens",
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "openai_tokens",
            "allow_cookies",
            "has_credentials",
            "available_secrets",
        ):
            with self.subTest(key=key), self.assertRaises(SecretValueValidationError):
                validate_no_raw_secret_values({key: "opaque-secret-material"})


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
