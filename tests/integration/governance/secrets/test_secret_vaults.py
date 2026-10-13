from __future__ import annotations

import ctypes
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.adapters.secrets.dotenv import DotenvSecretVault
from branespace.bootstrap.adapters.secrets.empty import EmptySecretVault
from branespace.bootstrap.adapters.secrets.env import EnvironmentSecretVault
from branespace.bootstrap.adapters.secrets.registry import (
    NamespaceSecretVaultRegistry,
    ReadOnlySecretVault,
    UnavailableSecretVault,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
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
        self.assertEqual(registry.read_secret(secret_ref).reveal(), "read-secret")
        registry.store_secret(secret_ref, secret_value)
        registry.update_secret(secret_ref, secret_value)
        registry.delete_secret(secret_ref)

        self.assertEqual(
            os_vault.calls,
            [
                ("has", secret_ref, None),
                ("read", secret_ref, None),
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
            lambda: registry.read_secret(secret_ref),
            lambda: registry.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: registry.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: registry.delete_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretBackendUnavailable) as context,
            ):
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
        self.assertEqual(vault.read_secret(secret_ref).reveal(), "read-secret")

        for operation in (
            lambda: vault.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.delete_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretNamespaceReadOnly) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("env", message)
            self.assertNotIn("API_KEY", message)
            self.assertNotIn("stored-value", message)

    def test_read_only_vault_rejects_wrong_namespace_with_sanitized_error(self) -> None:
        vault = ReadOnlySecretVault(namespace="env", vault=RecordingSecretVault())
        secret_ref = SecretRef(namespace="os", name="API_KEY")

        for operation in (
            lambda: vault.has_secret(secret_ref),
            lambda: vault.read_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretBackendUnavailable) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("os", message)
            self.assertNotIn("API_KEY", message)


class UnavailableSecretVaultTests(unittest.TestCase):
    def test_unavailable_vault_sanitizes_all_operation_errors(self) -> None:
        vault = UnavailableSecretVault(namespace="os")
        secret_ref = SecretRef(namespace="os", name="api_key")

        for operation in (
            lambda: vault.has_secret(secret_ref),
            lambda: vault.read_secret(secret_ref),
            lambda: vault.store_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.update_secret(secret_ref, SecretValue("stored-value")),
            lambda: vault.delete_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretBackendUnavailable) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("os", message)
            self.assertNotIn("api_key", message)
            self.assertNotIn("stored-value", message)


class EmptySecretVaultTests(unittest.TestCase):
    def test_empty_vault_read_secret_is_sanitized_unavailable(self) -> None:
        vault = EmptySecretVault()
        secret_ref = SecretRef(namespace="os", name="api_key")

        with self.assertRaises(SecretBackendUnavailable) as context:
            vault.read_secret(secret_ref)

        message = str(context.exception)
        self.assertIn("os", message)
        self.assertNotIn("api_key", message)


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

            secret_value = vault.read_secret(
                SecretRef(namespace="env", name="BRANESPACE_PRESENT_SECRET")
            )
            self.assertEqual(secret_value.reveal(), "environment-secret")
            self.assertNotIn("environment-secret", str(secret_value))
            self.assertNotIn("environment-secret", repr(secret_value))

            for missing_name in ("BRANESPACE_EMPTY_SECRET", "BRANESPACE_MISSING_SECRET"):
                with (
                    self.subTest(missing_name=missing_name),
                    self.assertRaises(SecretNotFound) as context,
                ):
                    vault.read_secret(SecretRef(namespace="env", name=missing_name))

                message = str(context.exception)
                self.assertIn("secret ref is not configured", message)
                self.assertNotIn(missing_name, message)
                self.assertNotIn("environment-secret", message)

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
            self.assertTrue(vault.has_secret(SecretRef(namespace="dotenv", name="DOUBLE_QUOTED")))
            self.assertTrue(vault.has_secret(SecretRef(namespace="dotenv", name="SINGLE_QUOTED")))
            self.assertFalse(vault.has_secret(SecretRef(namespace="dotenv", name="EMPTY")))
            self.assertFalse(vault.has_secret(SecretRef(namespace="dotenv", name="MISSING")))

            self.assertEqual(
                vault.read_secret(SecretRef(namespace="dotenv", name="PLAIN")).reveal(),
                "plain-secret",
            )
            self.assertEqual(
                vault.read_secret(SecretRef(namespace="dotenv", name="DOUBLE_QUOTED")).reveal(),
                "double-secret",
            )
            self.assertEqual(
                vault.read_secret(SecretRef(namespace="dotenv", name="SINGLE_QUOTED")).reveal(),
                "single-secret",
            )

            for missing_name in ("EMPTY", "MISSING"):
                with (
                    self.subTest(missing_name=missing_name),
                    self.assertRaises(SecretNotFound) as context,
                ):
                    vault.read_secret(SecretRef(namespace="dotenv", name=missing_name))

                message = str(context.exception)
                self.assertIn("secret ref is not configured", message)
                self.assertNotIn(str(dotenv_path), message)
                self.assertNotIn(missing_name, message)
                self.assertNotIn("plain-secret", message)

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

            with self.assertRaises(SecretNotFound) as context:
                vault.read_secret(SecretRef(namespace="dotenv", name="API_KEY"))

            message = str(context.exception)
            self.assertEqual(message, "secret ref is not configured")
            self.assertNotIn(str(dotenv_path), message)
            self.assertNotIn("missing.env", message)
            self.assertNotIn("API_KEY", message)

    def test_dotenv_invalid_utf8_read_error_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            dotenv_path.write_bytes(b"API_KEY=\xff")
            vault = DotenvSecretVault(path=dotenv_path)

            with self.assertRaises(SecretNotFound) as context:
                vault.read_secret(SecretRef(namespace="dotenv", name="API_KEY"))

            message = str(context.exception)
            self.assertEqual(message, "secret ref is not configured")
            self.assertNotIn(str(dotenv_path), message)
            self.assertNotIn("API_KEY", message)
            self.assertNotIn("\\xff", message)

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


class MacOSKeychainSecretVaultTests(unittest.TestCase):
    def test_reserved_boot_credentials_never_enter_ordinary_native_calls(self):
        vault, api = self._vault_with_fake_api()
        ref = SecretRef("os", "core-storage.synthetic-owned-reference")
        for action in (
            lambda: vault.has_secret(ref),
            lambda: vault.read_secret(ref),
            lambda: vault.store_secret(ref, SecretValue("synthetic-value")),
            lambda: vault.update_secret(ref, SecretValue("synthetic-value")),
            lambda: vault.delete_secret(ref),
        ):
            with self.assertRaises(SecretBackendUnavailable):
                action()
        self.assertEqual(api.calls, [])

    def test_store_has_update_delete_with_injected_security_api(self) -> None:
        vault, api = self._vault_with_fake_api()
        secret_ref = SecretRef(
            namespace="os",
            name="conn_0123456789abcdef0123456789abcdef.api_key",
        )

        vault.store_secret(secret_ref, SecretValue("initial-keychain-secret"))

        self.assertTrue(vault.has_secret(secret_ref))
        self.assertEqual(vault.read_secret(secret_ref).reveal(), "initial-keychain-secret")
        self.assertEqual(
            api.values[(vault.SERVICE_NAME, secret_ref.name)],
            "initial-keychain-secret",
        )

        vault.update_secret(secret_ref, SecretValue("rotated-keychain-secret"))

        self.assertEqual(
            api.values[(vault.SERVICE_NAME, secret_ref.name)],
            "rotated-keychain-secret",
        )

        vault.delete_secret(secret_ref)

        self.assertFalse(vault.has_secret(secret_ref))
        self.assertNotIn((vault.SERVICE_NAME, secret_ref.name), api.values)
        self.assertEqual(
            api.calls,
            [
                ("store", vault.SERVICE_NAME, secret_ref.name, "initial-keychain-secret"),
                ("has", vault.SERVICE_NAME, secret_ref.name, None),
                ("read", vault.SERVICE_NAME, secret_ref.name, None),
                ("update", vault.SERVICE_NAME, secret_ref.name, "rotated-keychain-secret"),
                ("delete", vault.SERVICE_NAME, secret_ref.name, None),
                ("has", vault.SERVICE_NAME, secret_ref.name, None),
            ],
        )

    def test_wrong_namespace_error_is_sanitized(self) -> None:
        vault, _api = self._vault_with_fake_api()
        secret_ref = SecretRef(
            namespace="dotenv",
            name="conn_0123456789abcdef0123456789abcdef.api_key",
        )
        raw_secret = "wrong-namespace-secret"

        for operation in (
            lambda: vault.has_secret(secret_ref),
            lambda: vault.read_secret(secret_ref),
            lambda: vault.store_secret(secret_ref, SecretValue(raw_secret)),
            lambda: vault.update_secret(secret_ref, SecretValue(raw_secret)),
            lambda: vault.delete_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretBackendUnavailable) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("os", message)
            self.assertNotIn(secret_ref.name, message)
            self.assertNotIn(raw_secret, message)

    def test_duplicate_store_leaves_final_value_without_leaking(self) -> None:
        vault, api = self._vault_with_fake_api()
        secret_ref = SecretRef(
            namespace="os",
            name="conn_0123456789abcdef0123456789abcdef.api_key",
        )

        vault.store_secret(secret_ref, SecretValue("first-duplicate-secret"))
        vault.store_secret(secret_ref, SecretValue("second-duplicate-secret"))

        self.assertEqual(
            api.values[(vault.SERVICE_NAME, secret_ref.name)],
            "second-duplicate-secret",
        )

    def test_missing_update_and_delete_raise_sanitized_not_found(self) -> None:
        vault, _api = self._vault_with_fake_api()
        secret_ref = SecretRef(
            namespace="os",
            name="conn_0123456789abcdef0123456789abcdef.api_key",
        )
        raw_secret = "missing-keychain-secret"

        for operation in (
            lambda: vault.read_secret(secret_ref),
            lambda: vault.update_secret(secret_ref, SecretValue(raw_secret)),
            lambda: vault.delete_secret(secret_ref),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretNotFound) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("secret ref is not configured", message)
            self.assertNotIn(secret_ref.name, message)
            self.assertNotIn(raw_secret, message)

    def _vault_with_fake_api(self) -> tuple[object, FakeSecurityAPI]:
        from branespace.bootstrap.adapters.secrets.macos_keychain import (
            MacOSKeychainSecretVault,
        )

        api = FakeSecurityAPI()
        return MacOSKeychainSecretVault(api=api), api


class LinuxSecretServiceVaultTests(MacOSKeychainSecretVaultTests):
    def _vault_with_fake_api(self) -> tuple[object, FakeSecurityAPI]:
        from branespace.bootstrap.adapters.secrets.linux_secret_service import (
            LinuxSecretServiceVault,
        )

        api = FakeSecurityAPI()
        return LinuxSecretServiceVault(api=api), api


class LinuxLibsecretAPITests(unittest.TestCase):
    def test_absent_native_library_does_not_fall_back(self) -> None:
        from branespace.bootstrap.adapters.secrets.linux_secret_service import LibsecretAPI
        from branespace.kernel.ports.substrate.secrets import SecretBackendPreconditionUnavailable

        with (
            patch("sys.platform", "linux"),
            patch("ctypes.CDLL", side_effect=OSError("private native diagnostic")),
        ):
            api = LibsecretAPI()
        self.assertFalse(api._ready)
        for action in (
            lambda: api.has("service", "account"),
            lambda: api.read("service", "account"),
            lambda: api.store("service", "account", "synthetic-value"),
            lambda: api.update("service", "account", "synthetic-value"),
            lambda: api.delete("service", "account"),
        ):
            with (
                self.subTest(action=action),
                self.assertRaisesRegex(
                    SecretBackendPreconditionUnavailable, "^secret backend is unavailable: os$"
                ),
            ):
                action()

    def test_missing_bus_prevents_even_opening_native_session(self) -> None:
        from branespace.bootstrap.adapters.secrets.linux_secret_service import LibsecretAPI
        from branespace.kernel.ports.substrate.secrets import SecretBackendPreconditionUnavailable

        with patch("sys.platform", "unsupported"):
            api = LibsecretAPI()
        api._ready = True
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaises(SecretBackendPreconditionUnavailable),
        ):
            api.store("service", "account", "synthetic-value")

    def test_oversize_and_invalid_utf8_rejected_before_opening_service(self) -> None:
        from branespace.bootstrap.adapters.secrets.linux_secret_service import LibsecretAPI
        from branespace.kernel.ports.substrate.secrets import SecretBackendPreconditionUnavailable

        with patch("sys.platform", "unsupported"):
            api = LibsecretAPI()
        for value in ("x" * (1024 * 1024 + 1), "bad-\ud800", ""):
            with (
                self.subTest(length=len(value)),
                patch.object(api, "_operation", side_effect=AssertionError("no native call")),
                self.assertRaises(SecretBackendPreconditionUnavailable),
            ):
                api.store("service", "account", value)


class MacOSSecurityAPITests(unittest.TestCase):
    def test_non_darwin_operations_are_sanitized_unavailable(self) -> None:
        with patch("sys.platform", "linux"):
            from branespace.bootstrap.adapters.secrets.macos_keychain import (
                MacOSSecurityAPI,
            )

            api = MacOSSecurityAPI()

        for operation in (
            lambda: api.has("ai.branespace.secrets", "api_key"),
            lambda: api.read("ai.branespace.secrets", "api_key"),
            lambda: api.store("ai.branespace.secrets", "api_key", "stored-value"),
            lambda: api.update("ai.branespace.secrets", "api_key", "stored-value"),
            lambda: api.delete("ai.branespace.secrets", "api_key"),
        ):
            with (
                self.subTest(operation=operation),
                self.assertRaises(SecretBackendUnavailable) as context,
            ):
                operation()

            message = str(context.exception)
            self.assertIn("os", message)
            self.assertNotIn("api_key", message)
            self.assertNotIn("stored-value", message)

    def test_read_invalid_utf8_is_sanitized_and_frees_content(self) -> None:
        from branespace.bootstrap.adapters.secrets.macos_keychain import (
            MacOSSecurityAPI,
        )

        security = FakeMacOSSecurityForRead(b"\xff")
        api = MacOSSecurityAPI()
        api._security = security

        with self.assertRaises(SecretBackendUnavailable) as context:
            api.read("ai.branespace.secrets", "api_key")

        message = str(context.exception)
        self.assertEqual(message, "secret backend is unavailable: os")
        self.assertNotIn("api_key", message)
        self.assertNotIn("\\xff", message)
        self.assertEqual(security.free_calls, 1)


class DefaultSecretVaultRegistryTests(unittest.TestCase):
    def test_default_registry_uses_macos_keychain_for_os_on_darwin(self) -> None:
        from branespace.bootstrap.adapters.secrets import registry as registry_module

        created_vaults: list[RecordingSecretVault] = []

        class FakeMacOSKeychainSecretVault(RecordingSecretVault):
            def __init__(self) -> None:
                super().__init__(has_secret=True)
                created_vaults.append(self)

        with (
            patch("sys.platform", "darwin"),
            patch.object(
                registry_module,
                "MacOSKeychainSecretVault",
                FakeMacOSKeychainSecretVault,
                create=True,
            ),
        ):
            registry = registry_module.default_secret_vault_registry()

        self.assertEqual(len(created_vaults), 1)
        self.assertTrue(registry.has_secret(SecretRef(namespace="os", name="api_key")))

    def test_default_registry_uses_linux_secret_service_on_linux(self) -> None:
        from branespace.bootstrap.adapters.secrets import registry as registry_module

        fake = RecordingSecretVault(has_secret=True)
        with (
            patch("sys.platform", "linux"),
            patch.object(registry_module, "LinuxSecretServiceVault", return_value=fake) as factory,
        ):
            registry = registry_module.default_secret_vault_registry()
        factory.assert_called_once_with()
        self.assertTrue(registry.has_secret(SecretRef("os", "synthetic_ref")))

    def test_default_registry_uses_unavailable_os_backend_on_unsupported_host(self) -> None:
        from branespace.bootstrap.adapters.secrets import registry as registry_module

        with patch("sys.platform", "freebsd"):
            registry = registry_module.default_secret_vault_registry()

        with self.assertRaises(SecretBackendUnavailable) as context:
            registry.has_secret(SecretRef(namespace="os", name="api_key"))

        message = str(context.exception)
        self.assertIn("os", message)
        self.assertNotIn("api_key", message)

    def test_default_registry_wraps_env_and_configured_dotenv_as_read_only(self) -> None:
        from branespace.bootstrap.adapters.secrets import registry as registry_module

        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            dotenv_path.write_text("BRANESPACE_DOTENV_SECRET=dotenv-secret\n", encoding="utf-8")

            with (
                patch("sys.platform", "linux"),
                patch.dict(
                    os.environ,
                    {"BRANESPACE_ENV_SECRET": "environment-secret"},
                    clear=False,
                ),
            ):
                registry = registry_module.default_secret_vault_registry(
                    dotenv_path=dotenv_path,
                )

                self.assertTrue(
                    registry.has_secret(SecretRef(namespace="env", name="BRANESPACE_ENV_SECRET"))
                )
                self.assertTrue(
                    registry.has_secret(
                        SecretRef(namespace="dotenv", name="BRANESPACE_DOTENV_SECRET")
                    )
                )

                for secret_ref in (
                    SecretRef(namespace="env", name="BRANESPACE_ENV_SECRET"),
                    SecretRef(namespace="dotenv", name="BRANESPACE_DOTENV_SECRET"),
                ):
                    with (
                        self.subTest(secret_ref=secret_ref),
                        self.assertRaises(SecretNamespaceReadOnly) as context,
                    ):
                        registry.store_secret(secret_ref, SecretValue("stored-value"))

                    message = str(context.exception)
                    self.assertIn(secret_ref.namespace, message)
                    self.assertNotIn(secret_ref.name, message)
                    self.assertNotIn("environment-secret", message)
                    self.assertNotIn("dotenv-secret", message)
                    self.assertNotIn("stored-value", message)

    def test_default_registry_without_dotenv_path_keeps_dotenv_unavailable(self) -> None:
        from branespace.bootstrap.adapters.secrets import registry as registry_module

        with patch("sys.platform", "linux"):
            registry = registry_module.default_secret_vault_registry(dotenv_path=None)

        with self.assertRaises(SecretBackendUnavailable) as context:
            registry.has_secret(SecretRef(namespace="dotenv", name="API_KEY"))

        message = str(context.exception)
        self.assertIn("dotenv", message)
        self.assertNotIn("API_KEY", message)


class RecordingSecretVault:
    def __init__(
        self,
        *,
        has_secret: bool = False,
        read_value: str = "read-secret",
    ) -> None:
        self._has_secret = has_secret
        self._read_value = read_value
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls.append(("has", secret_ref, None))
        return self._has_secret

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.calls.append(("read", secret_ref, None))
        return SecretValue(self._read_value)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))


class FakeSecurityAPI:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[str, str, str, str | None]] = []

    def has(self, service: str, account: str) -> bool:
        self.calls.append(("has", service, account, None))
        return (service, account) in self.values

    def read(self, service: str, account: str) -> str:
        self.calls.append(("read", service, account, None))
        try:
            return self.values[(service, account)]
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store(self, service: str, account: str, value: str) -> None:
        self.calls.append(("store", service, account, value))
        self.values[(service, account)] = value

    def update(self, service: str, account: str, value: str) -> None:
        self.calls.append(("update", service, account, value))
        if (service, account) not in self.values:
            raise SecretNotFound("secret ref is not configured")
        self.values[(service, account)] = value

    def delete(self, service: str, account: str) -> None:
        self.calls.append(("delete", service, account, None))
        try:
            del self.values[(service, account)]
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None


class FakeMacOSSecurityForRead:
    def __init__(self, data: bytes) -> None:
        self._data = ctypes.create_string_buffer(data)
        self.free_calls = 0

    def SecKeychainFindGenericPassword(
        self,
        _keychain: object,
        _service_length: int,
        _service_name: bytes,
        _account_length: int,
        _account_name: bytes,
        password_length: object,
        password_data: object,
        _item_ref: object,
    ) -> int:
        password_length._obj.value = len(self._data.raw) - 1
        password_data._obj.value = ctypes.addressof(self._data)
        return 0

    def SecKeychainItemFreeContent(self, _attr_list: object, _data: object) -> int:
        self.free_calls += 1
        return 0


if __name__ == "__main__":
    unittest.main()
