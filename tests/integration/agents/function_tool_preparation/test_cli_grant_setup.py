"""Profile grants through separate actual CLI owners and a synthetic trusted terminal."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from branespace.app.cli.main import main
from tests.integration.agents.function_tool_preparation import test_typed_coordinator as typed


class TypedProfileGrantCliTests(unittest.TestCase):
    def setUp(self):
        typed.local_authority_setup(self)
        self.displays = []

    def command(self, action):
        owner = self

        class Terminal:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def present_and_confirm_prepared(self, **values):
                owner.displays.append(values["display_bytes"])
                return True

            def present_and_select_exact(self, **values):
                owner.displays.append(values["display_bytes"])
                return 0

        out, err = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(out),
            redirect_stderr(err),
            patch(
                "branespace.app.cli.commands.agentic.agent_tool_setup.open_local_computer_execution_controlling_terminal",
                Terminal,
            ),
        ):
            code = main(
                [
                    "agent-tools",
                    "grant-requirements",
                    action,
                    "--home",
                    str(self.harness.home),
                    "--plugin-source-root",
                    str(self.harness.root),
                    "--preset",
                    self.profile.record.preset_id,
                    "--expected-preset-revision",
                    self.profile.record.revision,
                    "--computer-allowance",
                    "1",
                    "--delegation-lifetime-seconds",
                    "300",
                ]
            )
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        return json.loads(out.getvalue())

    def test_inspect_authorize_and_revoke_use_fresh_exact_requirements_without_starting_a_run(self):
        first = self.command("list")
        self.assertTrue(any(row["role"] == "leaf_effect" for row in first["requirements"]))
        self.command("authorize-all")
        active = self.command("list")
        self.assertTrue(
            all(
                row["grant_status"] == "active"
                for row in active["requirements"]
                if row["role"] != "conversation_context"
            )
        )
        # Context disclosure commits the exact live Run composition. A new CLI
        # runtime must review its own context grant through run-tools; it cannot
        # reuse another host generation's disclosure authority.
        before_context = next(
            row for row in first["requirements"] if row["role"] == "conversation_context"
        )
        next_context = next(
            row for row in active["requirements"] if row["role"] == "conversation_context"
        )
        self.assertEqual(next_context["grant_status"], "missing")
        self.assertNotEqual(before_context["grant"], next_context["grant"])
        self.command("revoke")
        last = self.command("list")
        self.assertEqual(sum(row["grant_status"] == "revoked" for row in last["requirements"]), 1)
        self.assertEqual(self.harness.requests(), [])
        self.assertTrue(all(display.isascii() for display in self.displays))
