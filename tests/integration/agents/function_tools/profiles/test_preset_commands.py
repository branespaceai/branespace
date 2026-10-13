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
    FunctionToolPresetError,
    FunctionToolPresetNotFound,
    FunctionToolPresetService,
    FunctionToolPresetUnavailable,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_preparation.storage.fixture import preset_service
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import (
    FUNCTION_TOOLS_PROFILE,
    LEGACY,
    ORIGIN,
    TIME,
    document,
)
from tests.integration.agents.function_tools.profiles.test_tool_options import (
    MODEL_ID,
    MODEL_PLUGIN,
    MODEL_PROVIDER,
)
from tests.integration.agents.runs.composition.test_sequential_preset_v5_store import (
    _document_v5,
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

    def test_instruction_profile_replacement_requires_its_own_exact_snapshot(self):
        legacy = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
        current = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
        options = self.options(execution_profile=legacy)
        created = self.service.create(
            document=self.body() | {"execution_profile": legacy},
            tool_options_snapshot_id=options.tool_options_snapshot_id,
            tool_binding_ids=[options.options[0].binding_id],
            **ORIGIN,
        ).preset
        self.assertEqual(self.service.get(created.preset_id).execution_profile, legacy)
        before = self.events()
        old_options = self.options(created, execution_profile=legacy)
        with self.assertRaises(FunctionToolPresetError):
            self.service.replace(
                preset_id=created.preset_id,
                expected_revision=created.revision,
                document=self.body() | {"execution_profile": current},
                tool_options_snapshot_id=old_options.tool_options_snapshot_id,
                tool_binding_ids=[old_options.options[0].binding_id],
                **ORIGIN,
            )
        self.assertEqual(self.service.get(created.preset_id), created)
        self.assertEqual(self.events(), before)
        new_options = self.options(created, execution_profile=current)
        self.assertEqual(new_options.model_contract_id, "model.infer.contextual_tools.v3")
        replaced = self.service.replace(
            preset_id=created.preset_id,
            expected_revision=created.revision,
            document=self.body() | {"execution_profile": current},
            tool_options_snapshot_id=new_options.tool_options_snapshot_id,
            tool_binding_ids=[new_options.options[0].binding_id],
            **ORIGIN,
        ).preset
        self.assertEqual(replaced.preset_id, created.preset_id)
        self.assertNotEqual(replaced.revision, created.revision)
        self.assertEqual(replaced.execution_profile, current)
        self.assertEqual(self.service.get(created.preset_id), replaced)
        self.assertEqual(len(self.events()), len(before) + 1)
        self.assertFalse(self.computer_calls.exists())

    def test_warming_observes_committed_revision_and_failure_preserves_saved_success(self):
        observed = []

        def warm(**values):
            with closing(connect_database(database_path(self.home))) as connection:
                self.assertFalse(connection.in_transaction)
                record = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(
                    values["preset_id"]
                )
                self.assertEqual(record.revision, values["expected_revision"])
                observed.append((record.preset_id, record.revision))
            raise RuntimeError("optional preparation unavailable")

        with patch(
            "branespace.app.services.agents.tools.preparation.profile."
            "warm_function_tool_profile_configuration",
            side_effect=warm,
        ):
            created = self.create()
            options = self.options(created)
            replaced = self.service.replace(
                preset_id=created.preset_id,
                expected_revision=created.revision,
                document=self.body() | {"display_name": "Saved despite warm failure"},
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[],
                **ORIGIN,
            ).preset
        self.assertEqual(
            observed,
            [(created.preset_id, created.revision), (replaced.preset_id, replaced.revision)],
        )
        self.assertEqual(self.service.get(created.preset_id), replaced)
        self.assertEqual(len(self.events()), len(self.before) + 2)
        self.assertFalse(self.computer_calls.exists())

    def test_rejected_save_does_not_publish_preparation(self):
        options = self.options()
        with patch(
            "branespace.app.services.agents.tools.preparation.profile."
            "warm_function_tool_profile_configuration"
        ) as warm:
            with self.assertRaises(FunctionToolPresetError):
                self.service.create(
                    document=self.body() | {"model_provider_plugin_id": "ai.branespace.foreign"},
                    tool_options_snapshot_id=options.tool_options_snapshot_id,
                    tool_binding_ids=[options.options[0].binding_id],
                    **ORIGIN,
                )
            warm.assert_not_called()
        self.assertEqual(self.events(), self.before)

    def test_current_selection_create_read_complete_replace_and_runtime_free_delete(self):
        created = self.create()
        selection = (
            self.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=self.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        self.assertEqual(created.computer_selection_id, selection.value)
        self.assertEqual(len(created.function_tool_bindings), 1)
        self.assertEqual(self.service.get(created.preset_id), created)
        options = self.options(created)
        replaced = self.service.replace(
            preset_id=created.preset_id,
            expected_revision=created.revision,
            document=self.body() | {"display_name": "Explicitly cleared"},
            tool_options_snapshot_id=options.tool_options_snapshot_id,
            tool_binding_ids=[],
            **ORIGIN,
        ).preset
        self.assertEqual(replaced.function_tool_bindings, ())
        asyncio.run(self.mounted.stop())
        reader = FunctionToolPresetService(
            home=self.home, storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(reader.get(created.preset_id), replaced)
        self.assertEqual(reader.list().presets, (replaced,))
        deleted = reader.delete(
            preset_id=replaced.preset_id, expected_revision=replaced.revision, **ORIGIN
        ).preset
        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(reader.list().presets, ())
        self.assertEqual(reader.get(created.preset_id), deleted)
        self.assertFalse(self.computer_calls.exists())
        self.assertEqual(len(self.events()), len(self.before) + 3)

    def test_raw_binding_or_selection_injection_and_unmounted_reference_never_write(self):
        options = self.options()
        for body in (
            self.body() | {"computer_selection_id": "sha256:" + "a" * 64},
            self.body() | {"function_tool_bindings": []},
            self.body() | {"computer_resource_reference": "00000000-0000-4000-8000-000000000000"},
            self.body() | {"model_provider_plugin_id": "ai.branespace.foreign"},
        ):
            with self.subTest(fields=tuple(body)), self.assertRaises(FunctionToolPresetError):
                self.service.create(
                    document=body,
                    tool_options_snapshot_id=options.tool_options_snapshot_id,
                    tool_binding_ids=[options.options[0].binding_id],
                    **ORIGIN,
                )
        self.assertEqual(self.events(), self.before)

    def test_origin_precedes_runtime_work_and_standalone_create_has_no_mounted_custody(self):
        with patch.object(
            self.service,
            "_require_mounted",
            side_effect=AssertionError("must reject before runtime work"),
        ) as mounted:
            with self.assertRaises(FunctionToolPresetError):
                self.service.create(
                    document={},
                    tool_options_snapshot_id="invalid",
                    tool_binding_ids=[],
                    command_origin="plugin",
                )
            mounted.assert_not_called()
        standalone = FunctionToolPresetService(
            home=self.home, storage_provider=sqlite_storage_provider(self.home)
        )
        with self.assertRaises(FunctionToolPresetUnavailable):
            standalone.create(
                document=self.body(),
                tool_options_snapshot_id="invalid",
                tool_binding_ids=[],
                **ORIGIN,
            )
        self.assertEqual(self.events(), self.before)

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

    def test_new_queries_filter_legacy_rows_before_pagination_and_cannot_delete_them(self):
        with sqlite_storage_provider(self.home).session() as storage:
            service = preset_service(storage)
            legacy = service.create(
                preset_id=LEGACY,
                document=_document_v5(display_name="Old", selection_digit="a"),
                timestamp=TIME,
                **ORIGIN,
            ).record
            service.set_default(
                preset_id=LEGACY, expected_revision=legacy.revision, timestamp=TIME, **ORIGIN
            )
        current = self.create()
        self.assertEqual(self.service.list(limit=1).presets, (current,))
        with self.assertRaises(FunctionToolPresetNotFound):
            self.service.get(LEGACY)
        with self.assertRaises(FunctionToolPresetNotFound):
            self.service.delete(preset_id=LEGACY, expected_revision=legacy.revision, **ORIGIN)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(
                SQLiteSequentialAgentRunCompositionPresetStore(connection).get_default().preset_id,
                LEGACY,
            )
