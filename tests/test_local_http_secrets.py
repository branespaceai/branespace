from __future__ import annotations

import inspect
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.command_idempotency import CommandIdempotencyCommandError
from branespace.app.services.connections import (
    CONNECTION_ONBOARD_COMMAND,
    ConnectionCommandError,
)
from branespace.app.services.local_http_secrets import (
    delete_secret_from_local_http,
    onboard_connection_from_local_http,
    store_secret_from_local_http,
    update_secret_from_local_http,
)
from branespace.app.services.secrets import (
    SecretCommandError,
)
from branespace.app.services.secrets.commands import (
    SECRET_DELETE_COMMAND,
    SECRET_STORE_COMMAND,
    SECRET_UPDATE_COMMAND,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.secrets import SecretVaultError
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
    read_events,
)
from tests.test_secret_commands import LOCAL_HTTP_EVENT_ORIGIN


class LocalHttpSecretCommandTests(unittest.TestCase):
    def test_secret_value_inputs_are_local_http_strings(self) -> None:
        store_annotations = inspect.get_annotations(store_secret_from_local_http, eval_str=True)
        update_annotations = inspect.get_annotations(update_secret_from_local_http, eval_str=True)

        self.assertIs(store_annotations["secret_value"], str)
        self.assertIs(update_annotations["secret_value"], str)

    def test_store_secret_from_local_http_redacts_digest_and_records_local_http_origin(
        self,
    ) -> None:
        raw_secret = "raw-local-http-secret-value"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()

            result = store_secret_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="store-1",
                secret_ref="os:openai.personal",
                secret_value=raw_secret,
                vault=vault,
            )
            events = read_events(app_home)
            rows = command_idempotency_rows(app_home)

        self.assertEqual(result.result_state, "completed")
        self.assertIsNotNone(result.secret)
        self.assertEqual(result.secret.event_type, SECRET_STORED_EVENT_TYPE)
        self.assertEqual(events[-1].payload["origin"], LOCAL_HTTP_EVENT_ORIGIN)
        self.assertEqual(vault.calls, [("store", "os:openai.personal")])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "completed")
        self.assertEqual(rows[0]["command_origin"], "local.http")
        self.assertEqual(rows[0]["command_name"], SECRET_STORE_COMMAND)
        self.assertNotIn(raw_secret, repr(rows[0]))
        self.assertNotIn(raw_secret, str(rows[0]["request_digest"]))

    def test_duplicate_store_with_different_secret_value_does_not_call_vault_again(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()
            kwargs = store_kwargs(app_home, vault=vault)

            first = store_secret_from_local_http(**kwargs, secret_value="first-secret")
            second = store_secret_from_local_http(**kwargs, secret_value="rotated-secret")

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(second.result_state, "duplicate_completed")
        self.assertIsNotNone(first.secret)
        self.assertIsNone(second.secret)
        self.assertEqual(vault.calls, [("store", "os:openai.personal")])

    def test_duplicate_onboarding_with_different_secret_value_does_not_call_vault_again(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()
            kwargs = onboard_kwargs(app_home, vault=vault, display_name="OpenAI")

            first = onboard_connection_from_local_http(
                **kwargs,
                secret_values={"api_key": "first-secret"},
            )
            second = onboard_connection_from_local_http(
                **kwargs,
                secret_values={"api_key": "rotated-secret"},
            )
            rows = connection_rows(app_home)

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(second.result_state, "duplicate_completed")
        self.assertIsNotNone(first.onboarding)
        self.assertIsNone(second.onboarding)
        self.assertEqual(len(vault.calls), 1)
        self.assertEqual(vault.calls[0][0], "store")
        self.assertEqual(len(rows), 1)

    def test_onboarding_conflicts_when_non_secret_shape_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            first = onboard_connection_from_local_http(
                **onboard_kwargs(app_home, vault=vault, display_name="OpenAI personal"),
                secret_values={"api_key": "first-secret"},
            )
            second = onboard_connection_from_local_http(
                **onboard_kwargs(app_home, vault=vault, display_name="OpenAI team"),
                secret_values={"api_key": "first-secret"},
            )
            rows = connection_rows(app_home)

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(second.result_state, "idempotency_conflict")
        self.assertIsNone(second.onboarding)
        self.assertEqual(len(vault.calls), 1)
        self.assertEqual(len(rows), 1)

    def test_update_and_delete_complete_and_record_local_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()

            stored = store_secret_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="store-1",
                secret_ref="os:openai.personal",
                secret_value="initial-secret",
                vault=vault,
            )
            updated = update_secret_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="update-1",
                secret_ref="os:openai.personal",
                secret_value="updated-secret",
                vault=vault,
            )
            deleted = delete_secret_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="delete-1",
                secret_ref="os:openai.personal",
                vault=vault,
            )
            events = [
                event
                for event in read_events(app_home)
                if event.event_type
                in {
                    SECRET_STORED_EVENT_TYPE,
                    SECRET_UPDATED_EVENT_TYPE,
                    SECRET_DELETED_EVENT_TYPE,
                }
            ]
            rows = command_idempotency_rows(app_home)

        self.assertEqual(stored.result_state, "completed")
        self.assertEqual(updated.result_state, "completed")
        self.assertEqual(deleted.result_state, "completed")
        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                SECRET_UPDATED_EVENT_TYPE,
                SECRET_DELETED_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["origin"] for event in events], [LOCAL_HTTP_EVENT_ORIGIN] * 3
        )
        self.assertEqual(
            [row["command_name"] for row in rows],
            [SECRET_STORE_COMMAND, SECRET_UPDATE_COMMAND, SECRET_DELETE_COMMAND],
        )
        self.assertEqual([row["command_origin"] for row in rows], ["local.http"] * 3)

    def test_secret_failure_marks_idempotency_failed_with_sanitized_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = FailingSecretVault()

            with self.assertRaises(SecretCommandError) as context:
                store_secret_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="store-invalid",
                    secret_ref="os:openai.personal",
                    secret_value="raw-invalid-secret",
                    vault=vault,
                )
            rows = command_idempotency_rows(app_home)

        self.assertIsNone(context.exception.__cause__)
        self.assertNotIn("raw-invalid-secret", str(context.exception))
        self.assertEqual(vault.calls, [("store", "os:openai.personal")])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "failed")
        self.assertEqual(rows[0]["failure_category"], "secret_command")
        self.assertEqual(rows[0]["failure_reason"], "command_failed")

    def test_stale_failure_finalization_does_not_mask_the_secret_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = FailingSecretVault()

            with (
                patch(
                    "branespace.app.services.local_http_secrets.commands.fail_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("stale reservation"),
                ),
                self.assertRaises(SecretCommandError),
            ):
                store_secret_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="store-invalid",
                    secret_ref="os:openai.personal",
                    secret_value="raw-invalid-secret",
                    vault=vault,
                )

            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_stale_completion_propagates_without_claiming_secret_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()

            with (
                patch(
                    "branespace.app.services.local_http_secrets.commands."
                    "complete_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("stale reservation"),
                ),
                self.assertRaisesRegex(CommandIdempotencyCommandError, "stale reservation"),
            ):
                store_secret_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="store-uncertain",
                    secret_ref="os:openai.personal",
                    secret_value="raw-secret",
                    vault=vault,
                )

            self.assertEqual(vault.calls, [("store", "os:openai.personal")])
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_invalid_secret_ref_is_rejected_before_idempotency_reservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()

            with self.assertRaisesRegex(SecretCommandError, "secret ref must use"):
                store_secret_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="store-invalid",
                    secret_ref="sk-live-not-for-digest",
                    secret_value="raw-invalid-secret",
                    vault=vault,
                )
            rows = command_idempotency_rows(app_home)

        self.assertEqual(vault.calls, [])
        self.assertEqual(rows, ())

    def test_onboarding_secret_bearing_settings_are_rejected_before_idempotency(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            with self.assertRaisesRegex(
                ConnectionCommandError,
                "settings must be a non-secret JSON object",
            ):
                onboard_connection_from_local_http(
                    **{
                        **onboard_kwargs(app_home, vault=vault, display_name="OpenAI"),
                        "settings": {"api_key": "sk-live-not-for-digest"},
                        "secret_values": {"api_key": "raw-onboarding-secret"},
                    }
                )
            rows = command_idempotency_rows(app_home)
            connections = connection_rows(app_home)

        self.assertEqual(vault.calls, [])
        self.assertEqual(rows, ())
        self.assertEqual(connections, ())

    def test_onboarding_invalid_explicit_secret_ref_is_rejected_before_idempotency(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            with self.assertRaisesRegex(ConnectionCommandError, "secret ref must use"):
                onboard_connection_from_local_http(
                    **{
                        **onboard_kwargs(app_home, vault=vault, display_name="OpenAI"),
                        "secret_values": {},
                        "explicit_secret_refs": {"api_key": "sk-live-not-for-digest"},
                    }
                )
            rows = command_idempotency_rows(app_home)
            connections = connection_rows(app_home)

        self.assertEqual(vault.calls, [])
        self.assertEqual(rows, ())
        self.assertEqual(connections, ())

    def test_onboarding_invalid_secret_value_requirement_is_rejected_before_idempotency(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            with self.assertRaisesRegex(
                ConnectionCommandError,
                "secret ref requirement name",
            ):
                onboard_connection_from_local_http(
                    **{
                        **onboard_kwargs(app_home, vault=vault, display_name="OpenAI"),
                        "secret_values": {"sk-live-not-for-digest": "raw-onboarding-secret"},
                    }
                )
            rows = command_idempotency_rows(app_home)
            connections = connection_rows(app_home)

        self.assertEqual(vault.calls, [])
        self.assertEqual(rows, ())
        self.assertEqual(connections, ())

    def test_onboarding_failure_marks_idempotency_failed_with_sanitized_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingSecretVault()

            with self.assertRaises(ConnectionCommandError) as context:
                onboard_connection_from_local_http(
                    **onboard_kwargs(app_home, vault=vault, display_name="OpenAI"),
                    secret_values={"api_key": "raw-onboarding-secret"},
                )
            rows = command_idempotency_rows(app_home)

        self.assertIsNone(context.exception.__cause__)
        self.assertNotIn("raw-onboarding-secret", str(context.exception))
        self.assertEqual(vault.calls, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["command_name"], CONNECTION_ONBOARD_COMMAND)
        self.assertEqual(rows[0]["state"], "failed")
        self.assertEqual(rows[0]["failure_category"], "connection_onboarding")
        self.assertEqual(rows[0]["failure_reason"], "command_failed")


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.refs: set[str] = set()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self.refs

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))
        self.refs.add(str(secret_ref))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))
        self.refs.add(str(secret_ref))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
        self.refs.discard(str(secret_ref))


class FailingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return False

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))
        raise SecretVaultError("raw vault failure details")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))
        raise SecretVaultError("raw vault failure details")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
        raise SecretVaultError("raw vault failure details")


def store_kwargs(app_home: Path, *, vault: RecordingSecretVault) -> dict[str, object]:
    return {
        "home": app_home,
        "authority_scope": f"app_home:{app_home}",
        "idempotency_key": "store-1",
        "secret_ref": "os:openai.personal",
        "vault": vault,
    }


def onboard_kwargs(
    app_home: Path,
    *,
    vault: RecordingSecretVault,
    display_name: str,
) -> dict[str, object]:
    return {
        "home": app_home,
        "authority_scope": f"app_home:{app_home}",
        "idempotency_key": "onboard-1",
        "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "display_name": display_name,
        "settings": {},
        "explicit_secret_refs": {},
        "set_default": False,
        "vault": vault,
    }


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT
                command_name,
                command_origin,
                request_digest,
                state,
                failure_category,
                failure_reason
            FROM command_idempotency
            ORDER BY
                CASE command_name
                    WHEN 'kernel.secrets.store' THEN 1
                    WHEN 'kernel.secrets.update' THEN 2
                    WHEN 'kernel.secrets.delete' THEN 3
                    WHEN 'kernel.connections.onboard' THEN 4
                    ELSE 99
                END,
                created_at
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def connection_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT connection_id, display_name, status
            FROM connections
            ORDER BY created_at, connection_id
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


if __name__ == "__main__":
    unittest.main()
