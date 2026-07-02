from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.adapters.secrets.dotenv import DotenvSecretVault
from branespace.bootstrap.adapters.secrets.env import EnvironmentSecretVault
from branespace.bootstrap.adapters.secrets.registry import (
    NamespaceSecretVaultRegistry,
    ReadOnlySecretVault,
    UnavailableSecretVault,
)
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import (
    SecretBackendUnavailable,
    SecretNamespaceReadOnly,
    SecretNotFound,
)
from branespace.kernel.services.secrets.service import SecretService


class NamespaceSecretVaultRegistryTests(unittest.TestCase):
    def test_registry_routes_operations_by_secret_ref_namespace(self) -> None:
        os_vault = RecordingSecretVault(has_secret=True)
        env_vault = RecordingSecretVault(has_secret=False)
        registry = NamespaceSecretVaultRegistry({"os": os_vault, "env": env_vault})
        secret_ref = SecretRef(namespace="os", name="api_key")
        secret_value = SecretValue("stored-value")

        self.assertTrue(registry.has_secret(secret_ref))
        registry.store_secret(secret_ref, secret_value)
        registry.update_secret(secret_ref, secret_value)
        registry.delete_secret(secret_ref)

        self.assertEqual(
            os_vault.calls,
            [
                ("has", secret_ref, None),
                ("store", secret_ref, secret_value),
                ("update", secret_ref, secret_value),
                ("delete", secret_ref, None),
            ],
        )
        self.assertEqual(env_vault.calls, [])

    def test_registry_rejects_unknown_namespace_with_sanitized_error(self) -> None:
        registry = NamespaceSecretVaultRegistry({"os": RecordingSecretVault()})
        secret_ref = SecretRef(namespace="missing", name="api_key")

        for operation in (
            lambda: registry.has_secret(secret_ref),
            lambda: registry.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: registry.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: registry.delete_secret(secret_ref),
        ):
            with self.subTest(operation=operation), self.assertRaises(
                SecretBackendUnavailable
            ) as context:
                operation()

            message = str(context.exception)
            self.assertIn("missing", message)
            self.assertNotIn("api_key", message)
            self.assertNotIn("stored-value", message)


class SecretServiceVaultOperationTests(unittest.TestCase):
    def test_store_update_delete_normalize_refs_and_wrap_raw_strings(self) -> None:
        vault = RecordingSecretVault()
        service = SecretService(vault=vault)
        update_value = SecretValue("updated-value")

        stored_ref = service.store_secret({"secret_ref": "os:api_key"}, "stored-value")
        updated_ref = service.update_secret("os:api_key", update_value)
        deleted_ref = service.delete_secret(SecretRef(namespace="os", name="api_key"))

        expected_ref = SecretRef(namespace="os", name="api_key")
        self.assertEqual(stored_ref, expected_ref)
        self.assertEqual(updated_ref, expected_ref)
        self.assertEqual(deleted_ref, expected_ref)
        self.assertIsInstance(vault.calls[0][2], SecretValue)
        self.assertEqual(vault.calls[0][2].reveal(), "stored-value")
        self.assertIs(vault.calls[1][2], update_value)
        self.assertEqual(
            vault.calls,
            [
                ("store", expected_ref, vault.calls[0][2]),
                ("update", expected_ref, update_value),
                ("delete", expected_ref, None),
            ],
        )
        self.assertNotIn("stored-value", str(vault.calls[0][2]))
        self.assertNotIn("updated-value", repr(update_value))

    def test_normalize_secret_value_wraps_strings_and_preserves_existing_values(self) -> None:
        service = SecretService(vault=RecordingSecretVault())
        existing_value = SecretValue("existing-value")

        wrapped_value = service.normalize_secret_value("raw-value")

        self.assertIsInstance(wrapped_value, SecretValue)
        self.assertEqual(wrapped_value.reveal(), "raw-value")
        self.assertIs(service.normalize_secret_value(existing_value), existing_value)


class ReadOnlySecretVaultTests(unittest.TestCase):
    def test_read_only_vault_delegates_presence_and_rejects_mutation(self) -> None:
        readable_vault = RecordingSecretVault(has_secret=True)
        vault = ReadOnlySecretVault(namespace="env", vault=readable_vault)
        secret_ref = SecretRef(namespace="env", name="API_KEY")

        self.assertTrue(vault.has_secret(secret_ref))

        for operation in (
            lambda: vault.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.delete_secret(secret_ref),
        ):
            with self.subTest(operation=operation), self.assertRaises(
                SecretNamespaceReadOnly
            ) as context:
                operation()

            message = str(context.exception)
            self.assertIn("env", message)
            self.assertNotIn("API_KEY", message)
            self.assertNotIn("stored-value", message)

    def test_read_only_vault_rejects_wrong_namespace_with_sanitized_error(self) -> None:
        vault = ReadOnlySecretVault(namespace="env", vault=RecordingSecretVault())
        secret_ref = SecretRef(namespace="os", name="API_KEY")

        with self.assertRaises(SecretBackendUnavailable) as context:
            vault.has_secret(secret_ref)

        message = str(context.exception)
        self.assertIn("os", message)
        self.assertNotIn("API_KEY", message)


class UnavailableSecretVaultTests(unittest.TestCase):
    def test_unavailable_vault_sanitizes_all_operation_errors(self) -> None:
        vault = UnavailableSecretVault(namespace="os")
        secret_ref = SecretRef(namespace="os", name="api_key")

        for operation in (
            lambda: vault.has_secret(secret_ref),
            lambda: vault.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.delete_secret(secret_ref),
        ):
            with self.subTest(operation=operation), self.assertRaises(
                SecretBackendUnavailable
            ) as context:
                operation()

            message = str(context.exception)
            self.assertIn("os", message)
            self.assertNotIn("api_key", message)
            self.assertNotIn("stored-value", message)


class EnvironmentSecretVaultTests(unittest.TestCase):
    def test_environment_vault_checks_presence_without_exposing_values(self) -> None:
        vault = EnvironmentSecretVault()

        with patch.dict(
            os.environ,
            {
                "BRANESPACE_PRESENT_SECRET": "environment-secret",
                "BRANESPACE_EMPTY_SECRET": "",
            },
            clear=False,
        ):
            self.assertTrue(
                vault.has_secret(SecretRef(namespace="env", name="BRANESPACE_PRESENT_SECRET"))
            )
            self.assertFalse(
                vault.has_secret(SecretRef(namespace="env", name="BRANESPACE_EMPTY_SECRET"))
            )
            self.assertFalse(
                vault.has_secret(SecretRef(namespace="env", name="BRANESPACE_MISSING_SECRET"))
            )

            with self.assertRaises(SecretNamespaceReadOnly) as context:
                vault.store_secret(
                    SecretRef(namespace="env", name="BRANESPACE_PRESENT_SECRET"),
                    SecretValue("stored-value"),
                )

            message = str(context.exception)
            self.assertIn("env", message)
            self.assertNotIn("BRANESPACE_PRESENT_SECRET", message)
            self.assertNotIn("environment-secret", message)
            self.assertNotIn("stored-value", message)

    def test_environment_vault_wrong_namespace_error_is_sanitized(self) -> None:
        vault = EnvironmentSecretVault()

        with self.assertRaises(SecretBackendUnavailable) as context:
            vault.has_secret(SecretRef(namespace="dotenv", name="BRANESPACE_SECRET"))

        message = str(context.exception)
        self.assertIn("dotenv", message)
        self.assertNotIn("BRANESPACE_SECRET", message)


class DotenvSecretVaultTests(unittest.TestCase):
    def test_dotenv_vault_checks_one_file_without_exposing_path_or_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            dotenv_path.write_text(
                "\n".join(
                    (
                        "# ignored comment",
                        "",
                        "PLAIN=plain-secret",
                        'DOUBLE_QUOTED="double-secret"',
                        "SINGLE_QUOTED='single-secret'",
                        "EMPTY=",
                    )
                ),
                encoding="utf-8",
            )
            vault = DotenvSecretVault(path=dotenv_path)

            self.assertTrue(vault.has_secret(SecretRef(namespace="dotenv", name="PLAIN")))
            self.assertTrue(
                vault.has_secret(SecretRef(namespace="dotenv", name="DOUBLE_QUOTED"))
            )
            self.assertTrue(
                vault.has_secret(SecretRef(namespace="dotenv", name="SINGLE_QUOTED"))
            )
            self.assertFalse(vault.has_secret(SecretRef(namespace="dotenv", name="EMPTY")))
            self.assertFalse(vault.has_secret(SecretRef(namespace="dotenv", name="MISSING")))

            with self.assertRaises(SecretNamespaceReadOnly) as context:
                vault.update_secret(
                    SecretRef(namespace="dotenv", name="PLAIN"),
                    SecretValue("stored-value"),
                )

            message = str(context.exception)
            self.assertIn("dotenv", message)
            self.assertNotIn(str(dotenv_path), message)
            self.assertNotIn("PLAIN", message)
            self.assertNotIn("plain-secret", message)
            self.assertNotIn("stored-value", message)

    def test_dotenv_missing_file_error_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / "missing.env"
            vault = DotenvSecretVault(path=dotenv_path)

            with self.assertRaises(SecretNotFound) as context:
                vault.has_secret(SecretRef(namespace="dotenv", name="API_KEY"))

            message = str(context.exception)
            self.assertIn("dotenv", message)
            self.assertNotIn(str(dotenv_path), message)
            self.assertNotIn("missing.env", message)
            self.assertNotIn("API_KEY", message)

    def test_dotenv_wrong_namespace_error_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            dotenv_path.write_text("API_KEY=dotenv-secret\n", encoding="utf-8")
            vault = DotenvSecretVault(path=dotenv_path)

            with self.assertRaises(SecretBackendUnavailable) as context:
                vault.has_secret(SecretRef(namespace="env", name="API_KEY"))

            message = str(context.exception)
            self.assertIn("env", message)
            self.assertNotIn(str(dotenv_path), message)
            self.assertNotIn("API_KEY", message)
            self.assertNotIn("dotenv-secret", message)


class RecordingSecretVault:
    def __init__(self, *, has_secret: bool = False) -> None:
        self._has_secret = has_secret
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls.append(("has", secret_ref, None))
        return self._has_secret

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))


if __name__ == "__main__":
    unittest.main()
