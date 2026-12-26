from __future__ import annotations

import tempfile
import unittest
from contextlib import closing

from branespace.app.services.governance.connections import (
    ConnectionCommandError,
    create_connection,
    delete_connection,
    disable_connection,
    get_connection,
    list_connections,
    onboard_connection,
    resolve_global_default_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    validate_connection_settings_against_schema,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionValidationError,
)
from branespace.kernel.domain.substrate.secrets import SECRET_DELETED_EVENT_TYPE
from tests.support.connections.fixtures import (
    LOCAL_HTTP_EVENT_ORIGIN,
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    RAW_SECRET,
    RecordingSecretVault,
    activate_openai_plugin,
    closed_object_schema,
    initialized_home,
    last_event_sequence,
    read_events,
    read_events_after,
)
from tests.support.substrate.home import sqlite_storage_provider


class ConnectionCommandTests(unittest.TestCase):
    def test_connection_string_bounds_preserve_unicode_character_semantics(self) -> None:
        schema = closed_object_schema({"label": {"type": "string", "minLength": 1, "maxLength": 2}})
        for label in ("a", "ab", "é", "🪐", "é🪐"):
            self.assertEqual(
                validate_connection_settings_against_schema({"label": label}, schema),
                {"label": label},
            )
        for label in ("", "abc", "🪐🪐🪐"):
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(ConnectionContractResolutionError, "declared bounds"),
            ):
                validate_connection_settings_against_schema({"label": label}, schema)
        self.assertEqual(validate_connection_settings_against_schema({}, schema), {})
        self.assertEqual(
            validate_connection_settings_against_schema(
                {"label": ""}, closed_object_schema({"label": {"type": "string", "maxLength": 0}})
            ),
            {"label": ""},
        )

    def test_connection_string_bounds_reject_invalid_optional_and_nested_declarations(self) -> None:
        for bounds in (
            {"minLength": -1},
            {"maxLength": -1},
            {"minLength": True},
            {"maxLength": False},
            {"minLength": 1.5},
            {"maxLength": "4"},
            {"minLength": 4, "maxLength": 3},
        ):
            for nested in (False, True):
                schema = closed_object_schema({"label": {"type": "string", **bounds}})
                if nested:
                    schema = closed_object_schema({"optional": schema})
                with (
                    self.subTest(bounds=bounds, nested=nested),
                    self.assertRaises(ConnectionContractResolutionError),
                ):
                    validate_connection_settings_against_schema({}, schema)
        for schema_type in ("integer", "number", "boolean", "object"):
            with (
                self.subTest(schema_type=schema_type),
                self.assertRaises(ConnectionContractResolutionError),
            ):
                validate_connection_settings_against_schema(
                    {},
                    closed_object_schema(
                        {
                            "field": {
                                "type": schema_type,
                                "maxLength": 8,
                            }
                        }
                    ),
                )

    def test_local_http_commands_record_local_http_connection_event_origins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            created = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI from HTTP",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            update_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_id=created.connection_id,
                display_name="OpenAI HTTP updated",
                settings={"organization_id": "org_http"},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            disable_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            events = read_events(app_home)

        self.assertEqual(created.event_type, CONNECTION_CREATED_EVENT_TYPE)
        connection_events = [
            event
            for event in events
            if event.event_type
            in {
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
                CONNECTION_DISABLED_EVENT_TYPE,
                CONNECTION_DELETED_EVENT_TYPE,
            }
        ]
        self.assertEqual(
            [event.event_type for event in connection_events],
            [
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
                CONNECTION_DISABLED_EVENT_TYPE,
                CONNECTION_DELETED_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["origin"] for event in connection_events],
            [LOCAL_HTTP_EVENT_ORIGIN] * 5,
        )

    def test_local_http_delete_generated_owned_secret_records_local_http_origins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI HTTP generated",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            before_delete_sequence = last_event_sequence(app_home)

            deleted = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_delete_sequence)

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(vault.revealed_calls()[-1], ("delete", generated_ref, None))
        self.assertEqual(
            [event.event_type for event in events],
            [SECRET_DELETED_EVENT_TYPE, CONNECTION_DELETED_EVENT_TYPE],
        )
        self.assertEqual(
            [event.payload["origin"] for event in events],
            [LOCAL_HTTP_EVENT_ORIGIN, LOCAL_HTTP_EVENT_ORIGIN],
        )

    def test_create_update_disable_delete_list_and_inspect_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            created = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={"organization_id": "org_123"},
                secret_refs={"api_key": "os:openai.personal"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            updated = update_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_id=created.connection_id,
                display_name="OpenAI team",
                settings={"organization_id": "org_456"},
                secret_refs={"api_key": "os:openai.team"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            disabled = disable_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            deleted = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            listed = list_connections(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )
            inspected = get_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
            )

        self.assertTrue(created.connection_id.startswith("conn_"))
        self.assertEqual(created.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(created.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(created.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertTrue(created.connection_type_digest.startswith("sha256:"))
        self.assertEqual(len(created.connection_type_digest), 71)
        self.assertEqual(created.display_name, "OpenAI personal")
        self.assertEqual(created.settings, {"organization_id": "org_123"})
        self.assertEqual(created.secret_refs, {"api_key": "os:openai.personal"})

        self.assertEqual(updated.connection_id, created.connection_id)
        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertEqual(updated.settings, {"organization_id": "org_456"})
        self.assertEqual(updated.secret_refs, {"api_key": "os:openai.team"})
        self.assertEqual(disabled.status, "disabled")
        self.assertFalse(disabled.already_disabled)
        self.assertEqual(deleted.status, "deleted")
        self.assertFalse(deleted.already_deleted)
        self.assertEqual(
            [record.connection_id for record in listed.connections], [created.connection_id]
        )
        self.assertEqual(inspected.connection.connection_id, created.connection_id)
        self.assertEqual(inspected.connection.status, "deleted")
        self.assertIsNotNone(inspected.connection.deleted_at)

    def test_create_requires_activated_connection_type_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConnectionCommandError,
                "connection type is not activated",
            ):
                create_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI personal",
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

    def test_create_maps_malformed_connection_type_id_to_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConnectionCommandError, "connection_type_id must be a lowercase dotted identifier"
            ) as context:
                create_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id="not valid",
                    display_name="OpenAI personal",
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertNotIsInstance(context.exception, ConnectionValidationError)

    def test_update_maps_malformed_connection_id_to_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConnectionCommandError, "connection_id must use conn_ plus 32 lowercase hex chars"
            ) as context:
                update_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_id="not valid",
                    display_name="OpenAI team",
                    settings={},
                    secret_refs={"api_key": "os:openai.team"},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertNotIsInstance(context.exception, ConnectionValidationError)

    def test_create_validates_closed_settings_schema_and_secret_refs(self) -> None:
        invalid_cases = (
            (
                {"unknown": "value"},
                {"api_key": "os:openai.personal"},
                "unknown setting",
            ),
            (
                {"api_key": "sk-test"},
                {"api_key": "os:openai.personal"},
                "unknown setting",
            ),
            (
                {"organization_id": "sk-test"},
                {"api_key": "os:openai.personal"},
                "settings must be a non-secret JSON object",
            ),
            (
                {},
                {},
                "missing required secret ref",
            ),
            (
                {},
                {"api_key": "os:openai.personal", "unknown": "os:extra"},
                "unknown secret ref requirement",
            ),
        )
        for settings, secret_refs, message in invalid_cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)

                with self.assertRaisesRegex(ConnectionCommandError, message):
                    create_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI personal",
                        settings=settings,
                        secret_refs=secret_refs,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )

    def test_connection_settings_reject_explicitly_permitted_secret_like_fields(self) -> None:
        schema = closed_object_schema(
            {
                "api_key": {"type": "object", "additionalProperties": False, "properties": {}},
            }
        )

        with self.assertRaisesRegex(ConnectionContractResolutionError, "secret-like setting"):
            validate_connection_settings_against_schema(
                {"api_key": {}},
                schema,
            )

    def test_connection_settings_reject_nested_secret_ref_markers(self) -> None:
        schema = closed_object_schema(
            {
                "advanced": closed_object_schema(
                    {
                        "credential_ref": closed_object_schema(
                            {"secret_ref": {"type": "string"}},
                        )
                    }
                )
            }
        )

        with self.assertRaisesRegex(ConnectionContractResolutionError, "secret_ref"):
            validate_connection_settings_against_schema(
                {"advanced": {"credential_ref": {"secret_ref": "os:openai.personal"}}},
                schema,
            )

    def test_connection_settings_reject_unsupported_schema_keywords(self) -> None:
        schema = closed_object_schema({"mode": {"type": "string", "const": "safe"}})

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "unsupported schema keyword"
        ):
            validate_connection_settings_against_schema(
                {"mode": "unsafe"},
                schema,
            )

    def test_connection_settings_reject_unsupported_keywords_for_omitted_optional_properties(
        self,
    ) -> None:
        schema = closed_object_schema({"mode": {"type": "string", "const": "safe"}})

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "unsupported schema keyword"
        ):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_unsupported_keywords_in_nested_optional_schema(
        self,
    ) -> None:
        schema = closed_object_schema(
            {"advanced": closed_object_schema({"mode": {"type": "string", "pattern": "^safe$"}})}
        )

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "unsupported schema keyword"
        ):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_omitted_optional_object_missing_closed_schema(
        self,
    ) -> None:
        schema = closed_object_schema({"advanced": {"type": "object", "properties": {}}})

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "additionalProperties false"
        ):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_malformed_required_in_nested_optional_schema(
        self,
    ) -> None:
        schema = closed_object_schema(
            {
                "advanced": closed_object_schema(
                    {
                        "nested": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {},
                            "required": "mode",
                        }
                    }
                )
            }
        )

        with self.assertRaisesRegex(ConnectionContractResolutionError, "required must be a list"):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_root_required_field_not_declared(
        self,
    ) -> None:
        schema = closed_object_schema({})
        schema["required"] = ["mode"]

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "required setting is not declared"
        ):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_nested_optional_required_field_not_declared(
        self,
    ) -> None:
        schema = closed_object_schema(
            {
                "advanced": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": ["mode"],
                }
            }
        )

        with self.assertRaisesRegex(
            ConnectionContractResolutionError, "required setting is not declared"
        ):
            validate_connection_settings_against_schema({}, schema)

    def test_connection_settings_reject_missing_or_unsupported_type_for_omitted_property(
        self,
    ) -> None:
        invalid_properties = (
            ({"mode": {}}, "schema type is not supported"),
            ({"mode": {"type": "array"}}, "schema type is not supported"),
        )

        for properties, message in invalid_properties:
            with self.subTest(properties=properties):
                schema = closed_object_schema(properties)

                with self.assertRaisesRegex(ConnectionContractResolutionError, message):
                    validate_connection_settings_against_schema({}, schema)

    def test_set_global_default_connection_requires_active_matching_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = set_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            disable_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaisesRegex(
                ConnectionCommandError, "default connection is unavailable"
            ):
                set_global_default_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    connection_id=created.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertEqual(result.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(result.connection_id, created.connection_id)
        self.assertIsNotNone(result.set_at)

    def test_resolve_global_default_connection_returns_active_valid_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = resolve_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            )

        self.assertTrue(result.available)
        self.assertIsNone(result.reason)
        self.assertEqual(result.default_connection_id, created.connection_id)
        self.assertIsNotNone(result.connection)
        self.assertEqual(result.connection.connection_id, created.connection_id)

    def test_resolve_global_default_connection_returns_unavailable_for_unusable_pointer(
        self,
    ) -> None:
        cases = ("disabled", "deleted", "digest_mismatch")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                created = create_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI personal",
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                set_global_default_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    connection_id=created.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                if case == "disabled":
                    disable_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        connection_id=created.connection_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                elif case == "deleted":
                    delete_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        connection_id=created.connection_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                else:
                    with closing(connect_database(database_path(app_home))) as connection:
                        SQLiteConnectionStore(connection).update(
                            connection_id=created.connection_id,
                            display_name=created.display_name,
                            connection_type_id=created.connection_type_id,
                            declaring_plugin_id=created.declaring_plugin_id,
                            connection_type_digest="sha256:" + "b" * 64,
                            settings=created.settings,
                            secret_refs=created.secret_refs,
                        )

                result = resolve_global_default_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                )

                self.assertFalse(result.available)
                self.assertEqual(result.default_connection_id, created.connection_id)
                self.assertIsNone(result.connection)
