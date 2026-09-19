"""Real CLI setup with disposable authority; only controlling-terminal I/O is synthetic."""

import io
import json
import unittest
from contextlib import ExitStack, closing, nullcontext, redirect_stderr, redirect_stdout
from unittest.mock import patch

from branespace.app.cli.commands.agentic import agent_tool_setup
from branespace.app.cli.main import main
from branespace.app.services.governance.connections.catalog import (
    recipient_review as remote_recipient_review,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.integration.extensions.mcp_gateway.catalog import test_catalog_authority as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class RemoteToolSetupCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteCatalogAuthorityTests.setUpClass()
        cls.addClassCleanup(fixture.RemoteCatalogAuthorityTests.tearDownClass)

    def setUp(self):
        self.f = fixture.RemoteCatalogAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.displays = []
        self.accept = True

    def command(self, *arguments, connection=None, source=None, allow_network=False):
        owner = self

        class Terminal:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def present_and_confirm_prepared(self, **values):
                owner.displays.append(values["display_bytes"])
                return owner.accept

            def present_and_select_exact(self, **values):
                owner.displays.append(values["display_bytes"])
                return 0 if owner.accept else len(values["accepted_phrases"]) - 1

        stdout, stderr = io.StringIO(), io.StringIO()
        mount = agent_tool_setup.load_and_mount_plugin_runtime

        def mounted_with_test_transport(**values):
            runtime = mount(**values)
            if allow_network:
                handler = next(
                    item.handler
                    for item in runtime.loading_result.provider_handlers
                    if item.capability_name == "mcp.catalog.read"
                )
                self.network_requests = resources.enter_context(
                    fault_server(
                        handler.__wrapped__.__globals__["http"],
                        lambda body, _: reply(body, {"tools": [tool("cli_echo")]}),
                    )
                )
            return runtime

        with (
            ExitStack() as resources,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            patch.object(
                agent_tool_setup, "load_and_mount_plugin_runtime", mounted_with_test_transport
            ),
            patch(
                "branespace.app.cli.commands.agentic.agent_tool_setup.open_local_computer_execution_controlling_terminal",
                Terminal,
            ),
            patch.object(
                remote_recipient_review,
                "open_local_computer_execution_controlling_terminal",
                Terminal,
            ),
            nullcontext()
            if allow_network
            else patch("socket.getaddrinfo", side_effect=AssertionError("setup attempted network")),
        ):
            code = main(
                [
                    "agent-tools",
                    *arguments,
                    "--home",
                    str(self.f.home),
                    "--plugin-source-root",
                    str(self.f.roots[0]),
                    "--source",
                    source or self.f.query["source_id"],
                    "--connection",
                    connection or self.f.connection.connection_id,
                ]
            )
        return code, stdout.getvalue(), stderr.getvalue()

    def test_client_selection_and_grant_survive_separate_cli_process_owners(self):
        for command in (
            ("remote-clients", "list"),
            ("remote-clients", "select"),
            ("catalog-grant-requirement", "show"),
            ("catalog-grant-requirement", "authorize"),
        ):
            code, out, err = self.command(*command)
            self.assertEqual(code, 0, repr(command) + out + err)
            json.loads(out)
        self.assertEqual(self.f.authority.inspect_saved(**self.f.query).grant_status, "active")
        code, out, err = self.command("catalog-grant-requirement", "revoke")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.f.authority.inspect_saved(**self.f.query).grant_status, "revoked")
        code, out, err = self.command("remote-clients", "clear")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["selection"]["state"], "cleared")
        self.assertTrue(all(display.isascii() for display in self.displays))

    def test_catalog_refresh_returns_admitted_tools_and_reopen_inspects_without_network(self):
        code, out, err = self.command("catalog-grant-requirement", "authorize")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.command("refresh", allow_network=True)
        self.assertEqual(code, 0, out + err)
        result = json.loads(out)
        self.assertEqual(result["status"], "observed", result)
        self.assertEqual(len(self.network_requests), 1)
        self.assertEqual(
            json.loads(result["response"]["catalog_canonical_json"])[0]["remote_tool_id"],
            "cli_echo",
        )
        code, out, err = self.command("list")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["catalog"]["operation_id"], result["operation_id"])

    def test_static_recipient_requires_actual_terminal_acceptance_and_records_cli_origin(self):
        connection = self.f.create(static=True)
        selectors = dict(
            connection=connection.connection_id, source=fixture.OWNER + ".source.static_bearer"
        )
        code, out, err = self.command("remote-clients", "select", **selectors)
        self.assertEqual(code, 0, out + err)
        self.accept = False
        code, _, _ = self.command("catalog-grant-requirement", "authorize", **selectors)
        self.assertEqual(code, 1)
        code, out, err = self.command("catalog-grant-requirement", "show", **selectors)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["grant_status"], "missing")
        self.accept = True
        code, out, err = self.command("catalog-grant-requirement", "authorize", **selectors)
        self.assertEqual(code, 0, out + err)
        with closing(connect_readonly_database(database_path(self.f.home))) as db:
            accepted = [
                event
                for event in SQLiteEventStore(db).list_events()
                if event.event_type == "kernel.agent_tool.recipient_acceptance.accepted"
                and event.payload["record"]["connection_id"] == connection.connection_id
            ]
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0].payload["presenter_origin"], "cli_tty")
        display = self.displays[-1].decode()
        self.assertIn(fixture.ENDPOINT, display)
        self.assertIn("do not guarantee credential confidentiality", display)
        self.assertNotIn("MCP_TEST_BEARER_DO_NOT_READ", display)
