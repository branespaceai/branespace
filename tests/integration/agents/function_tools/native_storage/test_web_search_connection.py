"""A real bound provider reads its saved connection from captured Core storage."""

import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.governance.connections.lifecycle import commands as connections
from branespace.app.services.governance.connections.lifecycle import queries, storage
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tools.native_storage.test_web_search import (
    SelectedWebSearchContract,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture

CONNECTION = "ai.fixture.native.connection.fixture"


class ConnectedSearchFixture(SelectedWorkerFixture):
    consume = SelectedWebSearchContract.consume
    native_traces = SelectedWebSearchContract.native_traces
    assert_search_completed = SelectedWebSearchContract.assert_search_completed

    def setup_connected(self, setup):
        install = test_preparation.options_fixture._install
        mount = fixture.ProfileFixture.mount

        def source(root, home, plugin_id, manifest, code, **values):
            if plugin_id == "ai.fixture.native":
                manifest["connection_types"] = [
                    {
                        "id": CONNECTION,
                        "display_name": "Synthetic search connection",
                        "aliases": [],
                        "settings_schema": {
                            "type": "object",
                            "properties": {"marker": {"type": "string"}},
                            "required": ["marker"],
                            "additionalProperties": False,
                        },
                        "secret_requirements": {},
                        "advertised_roles": ["web.search"],
                        "default_recommended": True,
                    }
                ]
                code = (
                    code.replace(
                        'provider_class="deterministic_test", data_egress_class="none")',
                        'provider_class="cloud_api", data_egress_class="external_provider", '
                        f"connection_type_id={CONNECTION!r})",
                    )
                    .replace(
                        "def handler(request, context):",
                        "def handler(request, context):\n"
                        f"    connection = context.require_default_connection({CONNECTION!r})\n"
                        "    assert connection.settings['marker'] == 'selected search connection'",
                    )
                    .replace(
                        "    def options(query, context):",
                        "    def options(query, context):\n"
                        "        assert context.require_bound_connection_settings()['marker'] "
                        "== 'selected search connection'",
                    )
                )
            return install(root, home, plugin_id, manifest, code, **values)

        def selected_mount(owner):
            connection = connections.create_connection(
                home=owner.home,
                plugin_source_roots=(owner.root,),
                connection_type_id=CONNECTION,
                display_name="Selected search connection",
                settings={"marker": "selected search connection"},
                secret_refs={},
                command_origin="local.cli",
                storage_provider=owner.provider,
            )
            connections.set_global_default_connection(
                home=owner.home,
                connection_type_id=CONNECTION,
                connection_id=connection.connection_id,
                command_origin="local.cli",
                storage_provider=owner.provider,
            )
            return mount(owner)

        with (
            patch.object(test_preparation.options_fixture, "_install", source),
            patch.object(fixture.ProfileFixture, "mount", selected_mount),
        ):
            SelectedWebSearchContract.setup_search(self, setup)

    def run_captured_connection(self):
        custody = self.consume()
        capture = queries.connection_storage
        expected = self.profile.agent.generation._publication_metadata.storage_provider
        calls = []

        def captured(provider):
            self.assertIs(provider, expected, "connection lookup reselected storage by home")
            calls.append(True)
            return capture(provider)

        with (
            patch.object(queries, "connection_storage", captured),
            patch.object(storage, "connection_storage", captured),
        ):
            self.assert_search_completed(execute_function_tool_cli_launch(custody))
        self.assertTrue(calls)


class SQLiteConnectedSearchTests(ConnectedSearchFixture, unittest.TestCase):
    def setUp(self):
        self.setup_connected(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def test_saved_search_connection_is_read_from_captured_provider(self):
        self.run_captured_connection()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConnectedSearchTests(ConnectedSearchFixture, unittest.TestCase):
    def setUp(self):
        self.setup_connected(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_saved_search_connection_is_read_from_captured_provider(self):
        self.run_captured_connection()


if __name__ == "__main__":
    unittest.main()
