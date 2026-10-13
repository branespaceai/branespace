"""Standalone CLI reads saved intent and preserves exact deletion fences."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.profiles import test_saved_presets as fixture
from tests.integration.agents.runs.composition.test_cli_sequential_presets import run_cli
from tests.integration.agents.runs.composition.test_sequential_preset_v5_store import (
    _document_v5,
)
from tests.support.substrate.home import initialized_home


class FunctionToolCliPresetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = initialized_home(Path(self.temp.name) / "home")
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteSequentialAgentRunCompositionPresetStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.service = SequentialAgentRunCompositionPresetService(
            presets=self.store, events=self.events, transactions=self.transactions
        )
        self.before_events = self.events.list_events()
        self.before = len(self.before_events)

    def create(self, value=None):
        return fixture.FunctionToolSavedPresetTests.create(self, value)

    def cli(self, *arguments):
        return run_cli(
            ["agent-runs", "function-tool-presets", *arguments, "--home", str(self.home)]
        )

    def test_reads_and_delete_work_without_runtime_and_preserve_cli_event_origin(self):
        created = self.create()
        count = len(self.events.list_events())
        for command in (("list",), ("show", fixture.PRESET)):
            code, output, error = self.cli(*command)
            self.assertEqual(code, 0, error)
            result = json.loads(output)
            preset = result["presets"][0] if command[0] == "list" else result
            self.assertEqual(
                preset["computer_selection_id"], created.document.computer_selection_id.value
            )
            self.assertEqual(preset["function_tool_bindings"][0]["ordinal"], 1)
            self.assertNotIn("arguments_schema_canonical_json", output)
            self.assertNotIn("contract_digest", output)
            self.assertNotIn("tool_options_snapshot_id", output)
        self.assertEqual(len(self.events.list_events()), count)
        code, output, error = self.cli(
            "delete", fixture.PRESET, "--expected-revision", created.revision
        )
        self.assertEqual(code, 0, error)
        self.assertTrue(json.loads(output)["changed"])
        self.assertEqual(json.loads(output)["preset"]["status"], "deleted")
        event = self.events.list_events()[-1]
        self.assertEqual(event.payload["command_origin"], "local.cli")
        self.assertEqual(event.actor_id, "local.node.operator")
        self.assertEqual(json.loads(self.cli("list")[1])["presets"], [])
        self.assertEqual(json.loads(self.cli("show", fixture.PRESET)[1])["status"], "deleted")

    def test_stale_revision_and_nonterminal_use_reject_without_mutation(self):
        created = self.create()
        code, output, error = self.cli(
            "delete", fixture.PRESET, "--expected-revision", "rev_" + "f" * 32
        )
        self.assertEqual((code, output), (1, ""))
        self.assertIn("revision", error)

        def in_use(store, **_):
            self.assertTrue(store._connection.in_transaction)
            return True

        with patch(
            "branespace.data_layer.sqlite.agents.conversation_turns.sequential_revision_use.SQLiteSequentialPresetRevisionUse.has_nonterminal_for_preset_revision",
            in_use,
        ):
            code, output, error = self.cli(
                "delete", fixture.PRESET, "--expected-revision", created.revision
            )
        self.assertEqual((code, output), (1, ""))
        self.assertIn("in use", error)
        self.assertEqual(self.store.get(fixture.PRESET), created)
        self.assertEqual(len(self.events.list_events()), self.before + 1)

    def test_family_filtered_pagination_and_legacy_isolation(self):
        self.create()
        legacy = self.service.create(
            preset_id=fixture.LEGACY,
            document=_document_v5(display_name="Old", selection_digit="b"),
            timestamp=fixture.TIME,
            **fixture.ORIGIN,
        ).record
        third_id = "preset_" + "3" * 32
        self.service.create(
            preset_id=third_id,
            document=fixture.document(empty=True),
            timestamp=fixture.TIME,
            **fixture.ORIGIN,
        )
        first = json.loads(self.cli("list", "--limit", "1")[1])
        self.assertEqual([preset["preset_id"] for preset in first["presets"]], [fixture.PRESET])
        self.assertEqual(first["next_after_preset_id"], fixture.PRESET)
        second = json.loads(
            self.cli("list", "--limit", "1", "--after-preset-id", first["next_after_preset_id"])[1]
        )
        self.assertEqual([preset["preset_id"] for preset in second["presets"]], [third_id])
        self.assertIsNone(second["next_after_preset_id"])
        self.assertEqual(self.cli("show", fixture.LEGACY)[0], 1)
        self.assertEqual(
            self.cli("delete", fixture.LEGACY, "--expected-revision", legacy.revision)[0], 1
        )
        self.assertEqual(self.cli("list", "--limit", "0")[0], 1)
        code, output, error = run_cli(
            ["agent-runs", "sequential-presets", "list", "--home", str(self.home)]
        )
        self.assertEqual(code, 0, error)
        self.assertNotIn(fixture.PRESET, output)
        self.assertNotIn(third_id, output)

    def test_sensitive_parser_omits_host_only_and_default_mutations(self):
        code, output, error = run_cli(["agent-runs", "function-tool-presets", "--help"])
        self.assertEqual(code, 0, error)
        self.assertIn("{list,show,delete}", output)
        self.assertIn("hosted System Profiles surface", output)
        for command in (
            "create",
            "replace",
            "set-default",
            "clear-default",
            "invoke",
            "private-sentinel",
        ):
            code, output, error = self.cli(command, "private-sentinel")
            self.assertEqual((code, output), (2, ""))
            self.assertEqual(
                error, "branespace: error: unrecognized arguments for sensitive command.\n"
            )
        self.assertEqual(self.events.list_events(), self.before_events)

    def test_provider_labels_are_quoted_data_in_terminal_output(self):
        base = fixture.document()
        binding = dict(base.function_tool_bindings.bindings[0].payload)
        description = "First line\n\x1b[2Jfake terminal command"
        definition = AgentToolDefinition.create(
            tool_alias="tool_0001",
            public_name=binding["public_name"],
            public_description=description,
            arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                binding["arguments_schema_canonical_json"]
            ),
        )
        binding.update(
            public_description=description,
            definition_digest=definition.payload["definition_digest"],
        )
        self.create(
            replace(base, function_tool_bindings=SavedToolBindingSet((SavedToolBinding(binding),)))
        )
        code, output, error = self.cli("show", fixture.PRESET)
        self.assertEqual(code, 0, error)
        self.assertNotIn("\x1b", output)
        self.assertIn("\\u001b[2J", output)
        self.assertEqual(
            json.loads(output)["function_tool_bindings"][0]["public_description"], description
        )
