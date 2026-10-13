from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.connections import (
    CONNECTION_CREATE_COMMAND,
    CONNECTION_DEFAULT_SET_COMMAND,
    CONNECTION_DELETE_COMMAND,
    CONNECTION_DISABLE_COMMAND,
    CONNECTION_UPDATE_COMMAND,
    ConnectionCommandError,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.app.services.governance.local_access.http_connections import (
    create_connection_from_local_http,
    delete_connection_from_local_http,
    disable_connection_from_local_http,
    set_global_default_connection_from_local_http,
    update_connection_from_local_http,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_UPDATED_EVENT_TYPE,
)
from tests.support.connections.fixtures import (
    LOCAL_HTTP_EVENT_ORIGIN,
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    connection_rows,
    initialized_home,
    read_events,
)
from tests.support.substrate.home import sqlite_storage_provider


class LocalHttpConnectionCommandTests(unittest.TestCase):
    def test_create_connection_reserves_idempotency_and_records_local_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            result = create_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="create-1",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI from HTTP",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )

            events = read_events(app_home)
            rows = command_idempotency_rows(app_home)

        self.assertEqual(result.command_origin, "local.http")
        self.assertEqual(result.result_state, "completed")
        self.assertIsNotNone(result.connection)
        self.assertEqual(result.connection.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events[-1].event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events[-1].payload["origin"], LOCAL_HTTP_EVENT_ORIGIN)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "completed")
        self.assertEqual(rows[0]["command_origin"], "local.http")
        self.assertEqual(rows[0]["command_name"], CONNECTION_CREATE_COMMAND)

    def test_duplicate_create_does_not_create_second_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            kwargs = create_kwargs(app_home, display_name="OpenAI from HTTP")

            first = create_connection_from_local_http(**kwargs)
            second = create_connection_from_local_http(**kwargs)

            rows = connection_rows(app_home)
            created_events = connection_events(app_home, CONNECTION_CREATED_EVENT_TYPE)

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(second.result_state, "duplicate_completed")
        self.assertIsNotNone(first.connection)
        self.assertIsNone(second.connection)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(created_events), 1)

    def test_same_key_different_non_secret_shape_conflicts_without_second_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            first = create_connection_from_local_http(
                **create_kwargs(app_home, display_name="OpenAI personal")
            )
            second = create_connection_from_local_http(
                **create_kwargs(app_home, display_name="OpenAI work")
            )

            rows = connection_rows(app_home)
            created_events = connection_events(app_home, CONNECTION_CREATED_EVENT_TYPE)

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(second.result_state, "idempotency_conflict")
        self.assertIsNone(second.connection)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(created_events), 1)

    def test_secret_bearing_settings_are_rejected_before_idempotency_reservation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            with self.assertRaisesRegex(
                ConnectionCommandError,
                "settings must be a non-secret JSON object",
            ):
                create_connection_from_local_http(
                    **{
                        **create_kwargs(app_home, display_name="OpenAI"),
                        "settings": {"api_key": "sk-live-not-for-digest"},
                    }
                )

            rows = command_idempotency_rows(app_home)
            connections = connection_rows(app_home)
            created_events = connection_events(app_home, CONNECTION_CREATED_EVENT_TYPE)

        self.assertEqual(rows, ())
        self.assertEqual(connections, ())
        self.assertEqual(created_events, ())

    def test_raw_secret_refs_are_rejected_before_idempotency_reservation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            with self.assertRaisesRegex(
                ConnectionCommandError,
                "secret ref must use",
            ):
                create_connection_from_local_http(
                    **{
                        **create_kwargs(app_home, display_name="OpenAI"),
                        "secret_refs": {"api_key": "sk-live-not-for-digest"},
                    }
                )

            rows = command_idempotency_rows(app_home)
            connections = connection_rows(app_home)
            created_events = connection_events(app_home, CONNECTION_CREATED_EVENT_TYPE)

        self.assertEqual(rows, ())
        self.assertEqual(connections, ())
        self.assertEqual(created_events, ())

    def test_update_disable_delete_and_default_commands_complete_with_local_http_origins(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection_from_local_http(
                **create_kwargs(app_home, idempotency_key="create-1", display_name="OpenAI")
            )
            assert created.connection is not None

            updated = update_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="update-1",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_id=created.connection.connection_id,
                display_name="OpenAI updated",
                settings={"organization_id": "org_http"},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )
            defaulted = set_global_default_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="default-1",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection.connection_id,
            )
            disabled = disable_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="disable-1",
                connection_id=created.connection.connection_id,
            )
            deleted = delete_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="delete-1",
                connection_id=created.connection.connection_id,
            )

            events = [
                event
                for event in read_events(app_home)
                if event.event_type
                in {
                    CONNECTION_CREATED_EVENT_TYPE,
                    CONNECTION_UPDATED_EVENT_TYPE,
                    CONNECTION_DEFAULT_SET_EVENT_TYPE,
                    CONNECTION_DISABLED_EVENT_TYPE,
                    CONNECTION_DELETED_EVENT_TYPE,
                }
            ]
            rows = command_idempotency_rows(app_home)

        self.assertEqual(updated.result_state, "completed")
        self.assertEqual(disabled.result_state, "completed")
        self.assertEqual(deleted.result_state, "completed")
        self.assertEqual(defaulted.result_state, "completed")
        self.assertIsNotNone(defaulted.default)
        self.assertEqual(
            [event.event_type for event in events],
            [
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
                CONNECTION_DISABLED_EVENT_TYPE,
                CONNECTION_DELETED_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["origin"] for event in events], [LOCAL_HTTP_EVENT_ORIGIN] * 5
        )
        self.assertEqual(
            [row["command_name"] for row in rows],
            [
                CONNECTION_CREATE_COMMAND,
                CONNECTION_UPDATE_COMMAND,
                CONNECTION_DEFAULT_SET_COMMAND,
                CONNECTION_DISABLE_COMMAND,
                CONNECTION_DELETE_COMMAND,
            ],
        )
        self.assertEqual([row["state"] for row in rows], ["completed"] * 5)

    def test_command_failure_raises_and_marks_idempotency_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(ConnectionCommandError, "connection type is not activated"):
                create_connection_from_local_http(
                    **create_kwargs(app_home, display_name="OpenAI without activation")
                )

            rows = command_idempotency_rows(app_home)
            created_events = connection_events(app_home, CONNECTION_CREATED_EVENT_TYPE)

        self.assertEqual(len(created_events), 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["command_name"], CONNECTION_CREATE_COMMAND)
        self.assertEqual(rows[0]["state"], "failed")
        self.assertEqual(rows[0]["failure_category"], "connection_command")
        self.assertEqual(rows[0]["failure_reason"], "command_failed")

    def test_stale_failure_finalization_does_not_mask_the_connection_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with (
                patch(
                    "branespace.app.services.governance.local_access.http_connections.commands."
                    "fail_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("stale reservation"),
                ),
                self.assertRaisesRegex(
                    ConnectionCommandError,
                    "connection type is not activated",
                ),
            ):
                create_connection_from_local_http(
                    **create_kwargs(app_home, display_name="OpenAI without activation")
                )

            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_stale_completion_propagates_without_claiming_connection_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            with (
                patch(
                    "branespace.app.services.governance.local_access.http_connections.commands."
                    "complete_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("stale reservation"),
                ),
                self.assertRaisesRegex(CommandIdempotencyCommandError, "stale reservation"),
            ):
                create_connection_from_local_http(
                    **create_kwargs(app_home, display_name="OpenAI uncertain completion")
                )

            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")
            self.assertEqual(len(connection_rows(app_home)), 1)


def create_kwargs(
    app_home: Path,
    *,
    idempotency_key: str = "create-1",
    display_name: str,
) -> dict[str, object]:
    return {
        "home": app_home,
        "storage_provider": sqlite_storage_provider(app_home),
        "authority_scope": f"app_home:{app_home}",
        "idempotency_key": idempotency_key,
        "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "display_name": display_name,
        "settings": {},
        "secret_refs": {"api_key": "env:OPENAI_API_KEY"},
    }


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT command_name, command_origin, state, failure_category, failure_reason
            FROM command_idempotency
            ORDER BY
                CASE command_name
                    WHEN 'kernel.connections.create' THEN 1
                    WHEN 'kernel.connections.update' THEN 2
                    WHEN 'kernel.connections.default_set' THEN 3
                    WHEN 'kernel.connections.disable' THEN 4
                    WHEN 'kernel.connections.delete' THEN 5
                    ELSE 99
                END,
                created_at
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def connection_events(app_home: Path, event_type: str) -> tuple[object, ...]:
    return tuple(event for event in read_events(app_home) if event.event_type == event_type)


if __name__ == "__main__":
    unittest.main()
