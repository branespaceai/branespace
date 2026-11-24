"""Closed settings metadata and explicit declaration-upgrade recovery, without provider calls."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connection_context import ModelProviderOptionsContext
from branespace.app.services.governance.connections import (
    ConnectionCommandError,
    create_connection,
    resolve_global_default_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    validate_connection_settings_against_schema,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.connections import CONNECTION_UPDATED_EVENT_TYPE
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    closed_object_schema,
    initialized_home,
    read_events,
)
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT, conformance_plugin_directory
from tests.support.substrate.home import sqlite_storage_provider


def budget_schema():
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": 32,
        "default": 8,
        "title": "Web search action budget",
        "description": "Requested searches, page opens and find-in-page actions per invocation.",
    }


class ConnectionSchemaBoundsTests(unittest.TestCase):
    def test_optional_string_choices_validate_saved_values_and_defaults(self):
        field = {"type": "string", "enum": ["balanced", "detailed"], "default": "balanced"}
        schema = closed_object_schema({"mode": field})
        for settings in ({}, {"mode": "detailed"}, {"mode": "balanced"}):
            self.assertEqual(
                validate_connection_settings_against_schema(settings, schema), settings
            )
        for invalid in ("other", "Detailed", 1, False, None):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ConnectionContractResolutionError),
            ):
                validate_connection_settings_against_schema({"mode": invalid}, schema)
        for change in (
            {"enum": []},
            {"enum": "balanced"},
            {"enum": None},
            {"enum": ["balanced", 1]},
            {"enum": ["balanced", "balanced"]},
            {"default": "other"},
            {"maxLength": 7},
            {"enum": ["balanced", "sk-synthetic-private-marker"]},
        ):
            with self.subTest(change=change), self.assertRaises(ConnectionContractResolutionError):
                validate_connection_settings_against_schema(
                    {}, closed_object_schema({"mode": field | change})
                )

    def test_optional_default_is_validated_but_never_inserted(self):
        schema = closed_object_schema({"budget": budget_schema()})
        for value in (1, 8, 32):
            self.assertEqual(
                validate_connection_settings_against_schema({"budget": value}, schema),
                {"budget": value},
            )
        self.assertEqual(validate_connection_settings_against_schema({}, schema), {})
        nested = closed_object_schema({"optional": schema | {"default": {}}})
        self.assertEqual(validate_connection_settings_against_schema({}, nested), {})
        self.assertEqual(
            validate_connection_settings_against_schema({"optional": {}}, nested), {"optional": {}}
        )

    def test_integer_bounds_reject_nonintegers_and_outside_values(self):
        schema = closed_object_schema({"budget": budget_schema()})
        for value in (True, False, None, "8", 8.0, -1, 0, 33, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ConnectionContractResolutionError):
                validate_connection_settings_against_schema({"budget": value}, schema)
        number = closed_object_schema(
            {"ratio": {"type": "number", "minimum": -0.5, "maximum": 1.5}}
        )
        for value in (-0.5, 0, 1.5):
            self.assertEqual(
                validate_connection_settings_against_schema({"ratio": value}, number),
                {"ratio": value},
            )
        for value in (-1, 2, True, float("inf")):
            with self.subTest(value=value), self.assertRaises(ConnectionContractResolutionError):
                validate_connection_settings_against_schema({"ratio": value}, number)

    def test_invalid_optional_metadata_and_bounds_are_rejected_when_omitted(self):
        changes = (
            {"minimum": True},
            {"maximum": False},
            {"minimum": "1"},
            {"minimum": float("nan")},
            {"maximum": float("inf")},
            {"minimum": 33, "maximum": 32},
            {"default": 0},
            {"default": 33},
            {"default": True},
            {"default": 8.0},
            {"default": "8"},
            {"title": 42},
            {"description": []},
            {"title": "\ud800"},
            {"enum": [8]},
            {"exclusiveMinimum": 0},
        )
        for change in changes:
            for nested in (False, True):
                schema = closed_object_schema({"budget": budget_schema() | change})
                if nested:
                    schema = closed_object_schema({"optional": schema})
                with (
                    self.subTest(change=change, nested=nested),
                    self.assertRaises(ConnectionContractResolutionError),
                ):
                    validate_connection_settings_against_schema({}, schema)
        for kind in ("string", "boolean", "object"):
            schema = closed_object_schema({"value": {"type": kind, "minimum": 1}})
            with self.subTest(kind=kind), self.assertRaises(ConnectionContractResolutionError):
                validate_connection_settings_against_schema({}, schema)

    def test_defaults_do_not_bypass_closed_fields_required_values_or_secret_rules(self):
        for default in ({"extra": 1}, {"required": True}, {}):
            item = closed_object_schema({"required": {"type": "integer"}})
            item.update(required=["required"], default=default)
            with (
                self.subTest(default=default),
                self.assertRaises(ConnectionContractResolutionError),
            ):
                validate_connection_settings_against_schema(
                    {}, closed_object_schema({"item": item})
                )
        secret_default = {"type": "string", "default": "sk-synthetic-private-marker"}
        with self.assertRaises(ConnectionContractResolutionError):
            validate_connection_settings_against_schema(
                {}, closed_object_schema({"value": secret_default})
            )

    def test_connection_upgrade_requires_explicit_update_and_preserves_secret_refs(self):
        with tempfile.TemporaryDirectory(prefix="connection-schema-upgrade-") as directory:
            root = Path(directory)
            home = initialized_home(directory)
            sources = root / "sources"
            plugin = sources / "provider.openai"
            shutil.copytree(conformance_plugin_directory("provider.openai"), plugin)
            roots = (sources, CORE_PLUGIN_SOURCE_ROOT)
            command = dict(
                home=home, plugin_id=OPENAI_PLUGIN_ID, command_origin=LOCAL_CLI_COMMAND_ORIGIN
            )
            sourced = dict(**command, plugin_source_roots=roots)
            install_plugin(**sourced)
            enable_plugin(**command)
            self.assertTrue(activate_plugin(**sourced).activated)
            created = create_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="Saved account",
                settings={},
                secret_refs={"api_key": "os:fixture.saved"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            def resolve():
                return resolve_global_default_connection(
                    storage_provider=sqlite_storage_provider(home),
                    home=home,
                    plugin_source_roots=roots,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                )

            self.assertTrue(resolve().available)
            manifest_path = plugin / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["version"] = "0.1.13"
            manifest["connection_types"][0]["settings_schema"]["properties"][
                "web_search_action_budget"
            ] = budget_schema()
            manifest_path.write_text(json.dumps(manifest))
            self.assertTrue(install_plugin(**sourced).release_replaced)
            enable_plugin(**command)
            self.assertTrue(activate_plugin(**sourced).activated)
            stale = resolve()
            self.assertFalse(stale.available)
            self.assertEqual(stale.reason, "default connection digest mismatch.")
            before = read_events(home)
            values = dict(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                connection_id=created.connection_id,
                display_name=created.display_name,
                secret_refs=dict(created.secret_refs),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(ConnectionCommandError):
                update_connection(**values, settings={"web_search_action_budget": 33})
            self.assertEqual(read_events(home), before)
            refreshed = update_connection(**values, settings={})
            self.assertNotEqual(refreshed.connection_type_digest, created.connection_type_digest)
            self.assertEqual(refreshed.secret_refs, created.secret_refs)
            self.assertEqual(refreshed.settings, {})
            self.assertTrue(resolve().available)
            self.assertEqual(
                [event.event_type for event in read_events(home)[len(before) :]],
                [CONNECTION_UPDATED_EVENT_TYPE],
            )
            updated = update_connection(**values, settings={"web_search_action_budget": 32})
            self.assertEqual(resolve().connection.settings, {"web_search_action_budget": 32})
            self.assertEqual(updated.secret_refs, created.secret_refs)
            context = ModelProviderOptionsContext(
                storage_provider=sqlite_storage_provider(home),
                app_home=home,
                plugin_source_roots=roots,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                bound_connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            )
            try:
                self.assertEqual(
                    context.require_bound_connection_settings(), {"web_search_action_budget": 32}
                )
            finally:
                context._invalidate_operation_scope()
