from __future__ import annotations

import unittest

from branespace.bootstrap.adapters.secrets.empty import EmptySecretVault
from branespace.kernel.domain.substrate.events import Event, EventValidationError
from branespace.kernel.domain.substrate.secrets import (
    SECRET_KEY_COMPACT_SUFFIXES,
    SECRET_KEY_SUFFIXES,
    SECRET_REFERENCE_COMPACT_KEYS,
    SECRET_REFERENCE_KEYS,
    SecretRef,
    SecretRefValidationError,
    SecretValueValidationError,
    is_secret_key,
    normalize_secret_key,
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

    def test_native_matching_preserves_the_previous_suffix_predicates(self) -> None:
        # Keep the previous predicate as a differential oracle for the native
        # matching optimization; normalization and classifications are unchanged.
        cases = {
            "",
            "_",
            "token_budget",
            "tokens_used",
            "secretary_contact",
            "credentialed_profile",
            "provider_secret_ref",
            "secret_ref_extra",
            "\ud800token",
            "token\udfff",
            "t\u0301oken",
            "\u202etoken",
            "\x00authorization\x00",
            "x" * 4096,
            "x" * 4096 + "token",
        }
        for suffix in SECRET_KEY_SUFFIXES | SECRET_KEY_COMPACT_SUFFIXES:
            for prefix in ("", "provider", "URL", "9"):
                for separator in ("", "_", "__", "-", ".", " ", "\u200b", "😀"):
                    for spelling in (suffix, suffix.upper(), suffix.title()):
                        for ending in ("", "_extra", "ed"):
                            cases.add(prefix + separator + spelling + ending)
        for key in sorted(cases):
            with self.subTest(key=key):
                self.assertEqual(is_secret_key(key), previous_secret_key_predicate(key))

    def test_secret_reference_exemptions_require_the_exact_original_spelling(self) -> None:
        for key in ("secret_ref", "secret_refs"):
            self.assertFalse(is_secret_key(key))
        for key in (
            "SecretRef",
            "SecretRefs",
            "SECRET_REF",
            "SECRET_REFS",
            "secret-ref",
            "secret refs",
            "secretref",
            "secretrefs",
            " secret_ref",
            "secret_ref_",
            "\u200bsecret_ref",
            "secret_refs😀",
        ):
            with self.subTest(key=key):
                self.assertTrue(is_secret_key(key))

    def test_native_matching_preserves_invalid_and_subclass_input_behavior(self) -> None:
        class UnhashableString(str):
            __hash__ = None

        class HostileString(str):
            def __hash__(self):
                raise RuntimeError("string_hash")

            def endswith(self, *_):
                raise RuntimeError("string_method")

            replace = strip = lower = endswith

        class HostileEquality(str):
            __hash__ = str.__hash__

            def __eq__(self, _):
                raise RuntimeError("string_equality")

        def result(function, value):
            try:
                return function(value)
            except Exception as exc:
                return type(exc), str(exc)

        values = [None, b"token", 3, True, [], {}]
        for subtype in (UnhashableString, HostileString, HostileEquality):
            values.extend(
                subtype(key) for key in ("token", "token_budget", "secret_ref", "SecretRef")
            )
        for index, value in enumerate(values):
            with self.subTest(index=index):
                self.assertEqual(
                    result(is_secret_key, value), result(previous_secret_key_predicate, value)
                )

    def test_event_payloads_keep_recursive_secret_and_metadata_validation(self) -> None:
        def event(payload):
            return Event(
                sequence=1,
                id="secret-key-test",
                event_type="test.settings",
                actor_id="local.operator",
                source="test.secret-keys",
                payload=payload,
                created_at="2026-09-14T00:00:00.000Z",
            )

        reference = {"secret_ref": "local:test-key"}
        for key in ("openaiApiKey", "providerAuthorization", "SecretRef", "secret-ref"):
            with self.subTest(key=key):
                payload = {"outer": [{"settings": {key: reference}}]}
                self.assertEqual(event(payload).payload, payload)
                with self.assertRaisesRegex(EventValidationError, "raw secret values"):
                    event({"outer": [{"settings": {key: "opaque-material"}}]})
        for key, value in (("max_tokens", 512), ("allow_cookies", False), ("available_secrets", 0)):
            with self.subTest(key=key):
                payload = {"outer": [{key: value}]}
                self.assertEqual(event(payload).payload, payload)
                with self.assertRaisesRegex(EventValidationError, "raw secret values"):
                    event({"outer": [{key: "opaque-material"}]})
        payload = {"outer": [reference, {"secret_refs": {"api_key": "local:test-key"}}]}
        self.assertEqual(event(payload).payload, payload)
        for invalid_reference in (
            {"secret_ref": ""},
            {"secret_ref": "local:test-key", "extra": True},
        ):
            with (
                self.subTest(invalid_reference=invalid_reference),
                self.assertRaisesRegex(EventValidationError, "raw secret values"),
            ):
                event({"outer": [invalid_reference]})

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


def previous_secret_key_predicate(key):
    normalized_key = normalize_secret_key(key)
    compact_key = normalized_key.replace("_", "")
    if normalized_key in SECRET_REFERENCE_KEYS or compact_key in SECRET_REFERENCE_COMPACT_KEYS:
        return key not in SECRET_REFERENCE_KEYS
    if any(
        normalized_key == suffix or normalized_key.endswith(f"_{suffix}")
        for suffix in SECRET_KEY_SUFFIXES
    ):
        return True
    return any(
        compact_key == suffix or compact_key.endswith(suffix)
        for suffix in SECRET_KEY_COMPACT_SUFFIXES
    )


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
