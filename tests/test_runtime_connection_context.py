from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.connections import (
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
)
from branespace.app.services.runtime_connection_context import (
    ProviderInvocationContext,
    RuntimeConnectionResolutionError,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)


class RuntimeConnectionContextTests(unittest.TestCase):
    def test_provider_context_resolves_own_default_connection_and_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI default",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=vault,
            )

            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            secret = connection.require_secret("api_key")

        self.assertEqual(connection.connection_id, created.connection_id)
        self.assertEqual(connection.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(connection.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(secret.reveal(), "runtime-secret")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", str(secret))
        self.assertNotIn("runtime-secret", repr(secret))

    def test_provider_context_rejects_connection_type_declared_by_other_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id="ai.branespace.other.provider",
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        message = str(error.exception)
        self.assertIn("connection type not owned by selected provider plugin", message)
        self.assertNotIn("runtime-secret", message)

    def test_provider_context_rejects_missing_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection missing", str(error.exception))

    def test_provider_context_rejects_disabled_default_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_openai_default_connection(app_home)
            disable_connection(
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection unavailable", str(error.exception))

    def test_provider_context_rejects_deleted_default_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_openai_default_connection(app_home)
            delete_connection(
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection unavailable", str(error.exception))

    def test_runtime_connection_rejects_missing_secret_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            connection = openai_context(
                app_home, RecordingReadableVault({})
            ).require_default_connection(OPENAI_CONNECTION_TYPE_ID)

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                connection.require_secret("missing")

        self.assertIn("secret requirement missing", str(error.exception))

    def test_runtime_connection_rejects_missing_secret_value_without_leaking_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            connection = openai_context(
                app_home, RecordingReadableVault({})
            ).require_default_connection(OPENAI_CONNECTION_TYPE_ID)

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                connection.require_secret("api_key")

        message = str(error.exception)
        self.assertIn("secret value not found", message)
        self.assertNotIn("OPENAI_API_KEY", message)


class RecordingReadableVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not write secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("runtime context must not delete secrets")


def create_openai_default_connection(app_home: Path):
    created = create_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return created


def openai_context(app_home: Path, vault: RecordingReadableVault) -> ProviderInvocationContext:
    return ProviderInvocationContext(
        app_home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        selected_provider_plugin_id=OPENAI_PLUGIN_ID,
        vault=vault,
    )
