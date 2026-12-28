"""Current mounted selection plus event-backed, family-isolated profile commands."""

from __future__ import annotations

import asyncio
import shutil
import unittest
from contextlib import closing
from dataclasses import fields
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets.function_tools import (
    FunctionToolPresetConflict,
    FunctionToolPresetService,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import (
    ORIGIN,
    document,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import TIME as TIME
from tests.integration.agents.function_tools.profiles.test_tool_options import (
    MODEL_ID,
    MODEL_PLUGIN,
    MODEL_PROVIDER,
)
from tests.integration.agents.runs.composition.sequential_preset_v5_store_support import (
    _document_v5 as _document_v5,
)
from tests.support.agents.sequential.runtime import COMPUTER_PLUGIN_ID, _write_computer_plugin
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolPresetCommandTests(unittest.TestCase):
    def setUp(self):
        options_fixture.FunctionToolOptionsTests.setUp(self)
        shutil.copytree(
            REPOSITORY_ROOT / "plugins" / "core.computer_resources",
            self.root / "core.computer_resources",
        )
        self.computer_calls = self.directory / "computer-calls"
        _write_computer_plugin(
            self.root,
            response_payload={"schema_version": 1, "outcome": "cancelled"},
            call_log_path=self.computer_calls,
        )
        for plugin_id in ("ai.branespace.core.computer_resources", COMPUTER_PLUGIN_ID):
            install_enable_activate_plugin(self.home, plugin_id, self.root)
        asyncio.run(self.mounted.stop())
        self.mounted = mount_plugin_runtime(
            home=self.home,
            source_roots=(self.root,),
            loading_result=load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=(self.root,)
            ),
        )
        resources = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )
        self.assertEqual(len(resources), 1)
        self.resource_reference = resources[0].descriptor.resource_reference
        self.service = FunctionToolPresetService(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(self.service.close)
        with closing(connect_database(database_path(self.home))) as connection:
            self.before = SQLiteEventStore(connection).list_events()

    def body(self):
        base = document()
        return {
            **{
                field.name: getattr(base, field.name)
                for field in fields(base)
                if field.name not in {"computer_selection_id", "function_tool_bindings"}
            },
            "memory_mode": base.memory_mode.value,
            "computer_resource_reference": self.resource_reference,
            "model_provider_id": MODEL_PROVIDER,
            "model_provider_plugin_id": MODEL_PLUGIN,
            "model_id": MODEL_ID,
        }

    def options(self, current=None, *, execution_profile=FUNCTION_TOOLS_PROFILE):
        return self.service.tool_options(
            model_provider_id=MODEL_PROVIDER,
            model_id=MODEL_ID,
            execution_profile=execution_profile,
            **(
                {"preset_id": current.preset_id, "preset_revision": current.revision}
                if current
                else {}
            ),
        )

    def create(self):
        options = self.options()
        return self.service.create(
            document=self.body(),
            tool_options_snapshot_id=options.tool_options_snapshot_id,
            tool_binding_ids=[options.options[0].binding_id],
            **ORIGIN,
        ).preset

    def events(self):
        with closing(connect_database(database_path(self.home))) as connection:
            return SQLiteEventStore(connection).list_events()

    def test_snapshot_must_match_current_preset_revision_and_nonterminal_fence_runs_under_write_lock(
        self,
    ):
        created = self.create()
        options = self.options(created)
        count = len(self.events())
        with self.assertRaises(FunctionToolPresetConflict):
            self.service.replace(
                preset_id=created.preset_id,
                expected_revision="rev_" + "f" * 32,
                document=self.body(),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[],
                **ORIGIN,
            )

        def in_use(store, **_):
            self.assertTrue(store._connection.in_transaction)
            return True

        with (
            patch(
                "branespace.data_layer.sqlite.agents.conversation_turns.sequential_revision_use.SQLiteSequentialPresetRevisionUse.has_nonterminal_for_preset_revision",
                in_use,
            ),
            self.assertRaises(FunctionToolPresetConflict),
        ):
            self.service.replace(
                preset_id=created.preset_id,
                expected_revision=created.revision,
                document=self.body(),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[],
                **ORIGIN,
            )
        self.assertEqual(self.service.get(created.preset_id), created)
        self.assertEqual(len(self.events()), count)

    def test_second_selection_check_under_write_lock_rolls_back_before_events(self):
        options = self.options()
        resolve = self.service._catalog.resolve
        calls = []

        def changing(**values):
            calls.append(values)
            if len(calls) == 2:
                raise FunctionToolPresetConflict("fixture_selection_changed")
            return resolve(**values)

        with (
            patch.object(self.service._catalog, "resolve", changing),
            self.assertRaises(FunctionToolPresetConflict),
        ):
            self.service.create(
                document=self.body(),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[options.options[0].binding_id],
                **ORIGIN,
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.events(), self.before)
        self.assertEqual(self.service.list().presets, ())
