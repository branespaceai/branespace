from __future__ import annotations

import ast
import inspect
import json
import sqlite3
import tempfile
import traceback
import unittest
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.governance.secrets import (
    SecretCommandError,
    SecretCommandOutcomeUnknown,
    SecretCommandResult,
    delete_secret,
    store_secret,
    update_secret,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable
from tests.support.connections.fixtures import LOCAL_HTTP_EVENT_ORIGIN
from tests.support.substrate.home import sqlite_storage_provider

UNTRUSTED_ORIGIN = "plugin.runtime"
SECRET_REF = "os:shared.openai.team"
INITIAL_SECRET = "initial-secret-value"
ROTATED_SECRET = "rotated-secret-value"


class SecretCommandTests(unittest.TestCase):
    def test_secret_commands_require_storage_and_vault_interfaces(self):
        from branespace.app.services.governance.secrets import commands

        for command in (store_secret, update_secret, delete_secret):
            for dependency in ("storage_provider", "vault"):
                self.assertIs(
                    inspect.signature(command).parameters[dependency].default,
                    inspect.Parameter.empty,
                )
        for node in ast.walk(ast.parse(inspect.getsource(commands))):
            imports = (
                (node.module,)
                if isinstance(node, ast.ImportFrom)
                else tuple(alias.name for alias in node.names)
                if isinstance(node, ast.Import)
                else ()
            )
            self.assertFalse(
                any(
                    name
                    and name.startswith(
                        (
                            "branespace.data_layer",
                            "branespace.app.runtime.storage",
                            "branespace.bootstrap.adapters",
                        )
                    )
                    for name in imports
                )
            )

    def test_store_secret_accepts_local_http_and_records_local_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            vault = RecordingSecretVault()

            result = store_secret(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                secret_ref="os:shared.openai.personal",
                secret_value=SecretValue("raw-http-secret"),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events(app_home)

        self.assertEqual(result.event_type, SECRET_STORED_EVENT_TYPE)
        self.assertEqual(events[-1].payload["origin"], LOCAL_HTTP_EVENT_ORIGIN)

    def test_store_update_delete_append_metadata_only_events_and_return_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            vault = RecordingSecretVault()

            initial_events = read_events(app_home)
            stored = store_secret(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                secret_ref=SECRET_REF,
                secret_value=INITIAL_SECRET,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            updated = update_secret(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                secret_ref=SECRET_REF,
                secret_value=SecretValue(ROTATED_SECRET),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            deleted = delete_secret(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                secret_ref=SECRET_REF,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            events = read_events(app_home)[len(initial_events) :]

        self.assertEqual(
            vault.revealed_calls(),
            (
                ("store", SECRET_REF, INITIAL_SECRET),
                ("update", SECRET_REF, ROTATED_SECRET),
                ("delete", SECRET_REF, None),
            ),
        )
        self.assertEqual(
            (stored, updated, deleted),
            (
                SecretCommandResult(
                    app_home=app_home,
                    secret_ref=SECRET_REF,
                    namespace="os",
                    event_type=SECRET_STORED_EVENT_TYPE,
                ),
                SecretCommandResult(
                    app_home=app_home,
                    secret_ref=SECRET_REF,
                    namespace="os",
                    event_type=SECRET_UPDATED_EVENT_TYPE,
                ),
                SecretCommandResult(
                    app_home=app_home,
                    secret_ref=SECRET_REF,
                    namespace="os",
                    event_type=SECRET_DELETED_EVENT_TYPE,
                ),
            ),
        )
        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                SECRET_UPDATED_EVENT_TYPE,
                SECRET_DELETED_EVENT_TYPE,
            ],
        )
        self.assertEqual([event.source for event in events], [SECRET_EVENT_SOURCE] * 3)
        self.assertEqual([event.actor_id for event in events], ["local-user"] * 3)

        expected_payload = {
            "secret_ref": SECRET_REF,
            "namespace": "os",
            "origin": {"surface": "cli", "authority": "trusted_local_command"},
        }
        self.assertEqual([event.payload for event in events], [expected_payload] * 3)
        for event in events:
            self.assertNotIn("connection_binding", event.payload)

        non_secret_surfaces = (
            repr((stored, updated, deleted)),
            json.dumps([plain_json(event.payload) for event in events], sort_keys=True),
            repr(events),
        )
        for raw_value in (INITIAL_SECRET, ROTATED_SECRET):
            with self.subTest(raw_value=raw_value):
                for surface in non_secret_surfaces:
                    self.assertNotIn(raw_value, surface)

    def test_commands_require_trusted_local_origin_before_creating_home(self) -> None:
        cases = (
            ("store_missing_origin", store_secret, None, "kernel.secrets.store"),
            ("store_untrusted_origin", store_secret, UNTRUSTED_ORIGIN, "kernel.secrets.store"),
            ("update_untrusted_origin", update_secret, UNTRUSTED_ORIGIN, "kernel.secrets.update"),
            ("delete_untrusted_origin", delete_secret, UNTRUSTED_ORIGIN, "kernel.secrets.delete"),
        )

        for label, command, origin, command_name in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"
                vault = RecordingSecretVault()

                with self.assertRaises(SecretCommandError) as context:
                    if command is delete_secret:
                        command(
                            storage_provider=sqlite_storage_provider(app_home),
                            home=app_home,
                            secret_ref=SECRET_REF,
                            command_origin=origin,
                            vault=vault,
                        )
                    else:
                        command(
                            storage_provider=sqlite_storage_provider(app_home),
                            home=app_home,
                            secret_ref=SECRET_REF,
                            secret_value=INITIAL_SECRET,
                            command_origin=origin,
                            vault=vault,
                        )

                message = str(context.exception)
                self.assertIn("not allowed", message)
                self.assertNotIn(INITIAL_SECRET, message)
                self.assert_sanitized_exception(
                    context.exception,
                    disallowed=(INITIAL_SECRET, command_name, origin or ""),
                )
                self.assertEqual(vault.calls, [])
                self.assertFalse(app_home.exists())

    def test_command_rejects_uninitialized_home_before_vault_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            vault = RecordingSecretVault()

            with self.assertRaisesRegex(
                SecretCommandError,
                "selected secret metadata storage is unavailable",
            ):
                store_secret(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    secret_ref=SECRET_REF,
                    secret_value=INITIAL_SECRET,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(vault.calls, [])
            self.assertFalse(database_path(app_home).exists())

    def test_vault_error_maps_to_sanitized_command_error_and_appends_no_event(self) -> None:
        raw_value = "vault-error-secret"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            initial_events = read_events(app_home)
            vault = FailingSecretVault(
                SecretBackendUnavailable(
                    f"backend failed with {raw_value} from /tmp/raw-secrets.env"
                )
            )

            with self.assertRaises(SecretCommandError) as context:
                store_secret(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    secret_ref=SECRET_REF,
                    secret_value=raw_value,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(read_events(app_home), initial_events)

        message = str(context.exception)
        self.assertIn("outcome is unknown", message)
        self.assertNotIn(raw_value, message)
        self.assertNotIn("/tmp/raw-secrets.env", message)
        self.assert_sanitized_exception(
            context.exception,
            disallowed=(raw_value, "/tmp/raw-secrets.env"),
        )

    def test_event_append_failure_after_vault_write_maps_to_sanitized_command_error(self) -> None:
        raw_value = "event-append-secret"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            vault = RecordingSecretVault()
            initial_events = read_events(app_home)

            with (
                patch.object(
                    SQLiteEventStore,
                    "append",
                    side_effect=sqlite3.OperationalError(f"append failed with {raw_value}"),
                ),
                self.assertRaises(SecretCommandOutcomeUnknown) as context,
            ):
                store_secret(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    secret_ref=SECRET_REF,
                    secret_value=raw_value,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(vault.revealed_calls(), (("store", SECRET_REF, raw_value),))
            self.assertEqual(read_events(app_home), initial_events)

        message = str(context.exception)
        self.assertIn("outcome is unknown", message)
        self.assertNotIn(raw_value, message)
        self.assert_sanitized_exception(context.exception, disallowed=(raw_value,))

    def assert_sanitized_exception(
        self,
        error: SecretCommandError,
        *,
        disallowed: Sequence[str],
    ) -> None:
        self.assertIsNone(error.__cause__)
        formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        surface = "\n".join((str(error), repr(error), formatted))
        for value in disallowed:
            if value:
                self.assertNotIn(value, surface)


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return any(call_secret_ref == secret_ref for _, call_secret_ref, _ in self.calls)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))

    def revealed_calls(self) -> tuple[tuple[str, str, str | None], ...]:
        return tuple(
            (
                operation,
                str(secret_ref),
                secret_value.reveal() if secret_value is not None else None,
            )
            for operation, secret_ref, secret_value in self.calls
        )


class FailingSecretVault:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def has_secret(self, secret_ref: SecretRef) -> bool:
        raise self.error

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise self.error

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise self.error

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise self.error


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): plain_json(nested_value) for key, nested_value in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [plain_json(nested_value) for nested_value in value]
    return value


if __name__ == "__main__":
    unittest.main()
