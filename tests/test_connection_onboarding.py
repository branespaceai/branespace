from __future__ import annotations

import json
import sqlite3
import tempfile
import traceback
import unittest
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.connections import (
    ConnectionCommandError,
    onboard_connection,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.secrets import SecretCommandError
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
)
from branespace.kernel.domain.secrets import (
    SECRET_STORED_EVENT_TYPE,
    SecretRef,
    SecretValue,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
HTTP_ORIGIN = "local.http"
RAW_SECRET = "onboard-secret-value"


class ConnectionOnboardingTests(unittest.TestCase):
    def test_generated_os_secret_onboarding_stores_secret_events_connection_and_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            result = onboard_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={"organization_id": "org_123"},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=True,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            events = read_events_after(app_home, before_sequence)

        generated_ref = f"os:{result.connection_id}.api_key"
        self.assertEqual(vault.revealed_calls(), (("store", generated_ref, RAW_SECRET),))
        self.assertEqual(result.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(result.secret_event_types, (SECRET_STORED_EVENT_TYPE,))
        self.assertTrue(result.default_set)
        self.assertEqual(result.secret_refs, {"api_key": generated_ref})
        self.assertEqual(result.settings, {"organization_id": "org_123"})

        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
            ],
        )
        secret_payload = events[0].payload
        self.assertEqual(secret_payload["secret_ref"], generated_ref)
        self.assertEqual(
            secret_payload["connection_binding"],
            {"connection_id": result.connection_id, "requirement_name": "api_key"},
        )

        non_secret_surfaces = (
            repr(result),
            repr(events),
            json.dumps([plain_json(event.payload) for event in events], sort_keys=True),
        )
        for surface in non_secret_surfaces:
            self.assertNotIn(RAW_SECRET, surface)

    def test_explicit_existing_env_ref_without_value_creates_connection_without_secret_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault(existing_refs=("env:OPENAI_API_KEY",))

            result = onboard_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI env",
                settings={},
                secret_values={},
                explicit_secret_refs={"api_key": "env:OPENAI_API_KEY"},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_sequence)

        self.assertEqual(vault.revealed_calls(), ())
        self.assertEqual(result.secret_event_types, ())
        self.assertFalse(result.default_set)
        self.assertEqual(result.secret_refs, {"api_key": "env:OPENAI_API_KEY"})
        self.assertEqual([event.event_type for event in events], [CONNECTION_CREATED_EVENT_TYPE])

    def test_explicit_read_only_ref_with_value_rejects_before_mutation(self) -> None:
        cases = ("env:OPENAI_API_KEY", "dotenv:OPENAI_API_KEY")
        for explicit_ref in cases:
            with self.subTest(explicit_ref=explicit_ref), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_openai_plugin(app_home)
                before_sequence = last_event_sequence(app_home)
                vault = RecordingSecretVault(existing_refs=(explicit_ref,))

                with self.assertRaises(SecretCommandError) as context:
                    onboard_connection(
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI read-only",
                        settings={},
                        secret_values={"api_key": RAW_SECRET},
                        explicit_secret_refs={"api_key": explicit_ref},
                        set_default=False,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=vault,
                    )

                self.assertEqual(vault.calls, [])
                self.assertEqual(read_events_after(app_home, before_sequence), ())
                self.assert_sanitized_exception(context.exception, disallowed=(RAW_SECRET,))

    def test_missing_required_secret_and_unknown_requirement_reject_before_mutation(
        self,
    ) -> None:
        cases = (
            "missing_required",
            "unknown_value_requirement",
            "unknown_explicit_ref_requirement",
        )
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_openai_plugin(app_home)
                before_sequence = last_event_sequence(app_home)
                vault = RecordingSecretVault()
                secret_values = {}
                explicit_secret_refs = {}
                expected_message = "missing required secret"
                if case == "unknown_value_requirement":
                    secret_values = {"api_key": RAW_SECRET, "extra": "extra-secret"}
                    expected_message = "unknown secret requirement"
                elif case == "unknown_explicit_ref_requirement":
                    explicit_secret_refs = {
                        "api_key": "os:openai.personal",
                        "extra": "os:extra",
                    }
                    expected_message = "unknown secret requirement"

                with self.assertRaisesRegex(ConnectionCommandError, expected_message):
                    onboard_connection(
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI invalid",
                        settings={},
                        secret_values=secret_values,
                        explicit_secret_refs=explicit_secret_refs,
                        set_default=False,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=vault,
                    )

                self.assertEqual(vault.calls, [])
                self.assertEqual(read_events_after(app_home, before_sequence), ())

    def test_event_failure_after_generated_vault_write_cleans_generated_ref_safely(
        self,
    ) -> None:
        raw_value = "event-failure-onboard-secret"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            class FailingEventStore:
                def __init__(self, connection: object) -> None:
                    self.connection = connection

                def append(self, **kwargs: object) -> object:
                    raise sqlite3.OperationalError(f"append failed with {raw_value}")

            with (
                patch(
                    "branespace.app.services.connections.onboarding.SQLiteEventStore",
                    FailingEventStore,
                ),
                self.assertRaises(SecretCommandError) as context,
            ):
                onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI failure",
                    settings={},
                    secret_values={"api_key": raw_value},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(read_events_after(app_home, before_sequence), ())

        stored_call, cleanup_call = vault.revealed_calls()
        self.assertEqual(stored_call[0], "store")
        self.assertEqual(stored_call[2], raw_value)
        self.assertEqual(cleanup_call, ("delete", stored_call[1], None))
        self.assert_sanitized_exception(context.exception, disallowed=(raw_value,))

    def test_origin_denial_happens_before_home_creation_and_vault_writes(self) -> None:
        cases = (None, HTTP_ORIGIN)
        for command_origin in cases:
            with (
                self.subTest(command_origin=command_origin),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                app_home = Path(tmpdir) / ".branespace"
                vault = RecordingSecretVault()

                with self.assertRaises(SecretCommandError) as context:
                    onboard_connection(
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI denied",
                        settings={},
                        secret_values={"api_key": RAW_SECRET},
                        explicit_secret_refs={},
                        set_default=False,
                        command_origin=command_origin,
                        vault=vault,
                    )

                self.assertFalse(app_home.exists())
                self.assertEqual(vault.calls, [])
                self.assert_sanitized_exception(
                    context.exception,
                    disallowed=(RAW_SECRET, command_origin or ""),
                )

    def assert_sanitized_exception(
        self,
        error: Exception,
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
    def __init__(self, *, existing_refs: Sequence[str] = ()) -> None:
        self.existing_refs = {SecretRef.parse(secret_ref) for secret_ref in existing_refs}
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return secret_ref in self.existing_refs or any(
            call_secret_ref == secret_ref for _, call_secret_ref, _ in self.calls
        )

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


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def activate_openai_plugin(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def last_event_sequence(app_home: Path) -> int:
    events = read_events(app_home)
    if not events:
        return 0
    return events[-1].sequence


def read_events_after(app_home: Path, sequence: int):
    return tuple(event for event in read_events(app_home) if event.sequence > sequence)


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
