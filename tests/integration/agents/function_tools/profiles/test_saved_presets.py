"""Real event/SQLite lifecycle for the additive, non-authorizing preset family."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets.commands import (
    SequentialAgentRunCompositionPresetCommandError,
    delete_sequential_agent_run_composition_preset,
)
from branespace.app.services.agents.sequential_presets.queries import (
    SequentialAgentRunCompositionPresetQueryNotFound,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    preset_result,
)
from branespace.data_layer.sqlite.agents.sequential_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.sequential_presets.function_tool_replay import (
    rebuild_function_tool_preset,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_family,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetDeleted,
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)
from tests.contract.tools.agent.test_binding_authority import typed_binding_payload
from tests.integration.agents.runs.composition.test_sequential_preset_v5_store import (
    _document_v5,
)

PRESET = "preset_" + "1" * 32
LEGACY = "preset_" + "2" * 32
TIME = "2026-09-06T12:00:00.000Z"
LATER = "2026-09-06T12:01:00.000Z"
ORIGIN = {"command_origin": "local.http", "actor_id": "local.node.operator"}


def document(*, empty=False, execution_profile=FUNCTION_TOOLS_PROFILE):
    base = _document_v5(display_name="Notes tools", selection_digit="a")
    bindings = () if empty else (SavedToolBinding(typed_binding_payload()),)
    return SequentialAgentRunFunctionToolPresetDocument(
        **{field.name: getattr(base, field.name) for field in fields(base)},
        function_tool_bindings=SavedToolBindingSet(bindings),
        execution_profile=execution_profile,
    )


class FunctionToolSavedPresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template_dir = tempfile.TemporaryDirectory()
        cls.template = Path(cls.template_dir.name) / "template.sqlite3"
        connection = connect_database(cls.template)
        try:
            run_migrations(connection, load_migrations())
        finally:
            connection.close()

    @classmethod
    def tearDownClass(cls):
        cls.template_dir.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.path = self.home / "data" / "branespace.sqlite3"
        self.path.parent.mkdir()
        shutil.copyfile(self.template, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.store = SQLiteSequentialAgentRunCompositionPresetStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.in_use = False
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.service = SequentialAgentRunCompositionPresetService(
            presets=self.store,
            events=self.events,
            transactions=self.transactions,
            revision_use=SimpleNamespace(
                has_nonterminal_for_preset_revision=lambda **_: self.in_use
            ),
        )

    def create(self, value=None):
        return self.service.create(
            preset_id=PRESET,
            document=document() if value is None else value,
            timestamp=TIME,
            **ORIGIN,
        ).record

    def rebuild(self, preset_id=PRESET):
        with self.transactions.transaction() as scope:
            return rebuild_function_tool_preset(
                self.connection, transactions=self.transactions, scope=scope, preset_id=preset_id
            )

    def test_exact_bindings_and_stable_selection_survive_event_storage_and_reopen(self):
        created = self.create()
        events = self.events.list_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0].event_type, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE
        )
        self.assertEqual(
            events[0].payload["family"], SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        )
        self.assertEqual(
            events[0].payload["function_tool_binding_set_digest"],
            document().function_tool_bindings.digest,
        )
        self.assertEqual(
            events[0].payload["function_tool_bindings"][0],
            document().function_tool_bindings.bindings[0].payload,
        )
        with closing(connect_database(self.path)) as reopened:
            actual = SQLiteSequentialAgentRunCompositionPresetStore(reopened).get(PRESET)
        self.assertEqual(actual, created)
        projected = preset_result(actual)
        self.assertEqual(
            projected.function_tool_binding_set_digest, document().function_tool_bindings.digest
        )
        self.assertEqual(projected.computer_selection_id, document().computer_selection_id.value)

    def test_empty_contextual_profile_survives_replace_reopen_and_canonical_rebuild(self):
        created = self.create(document(empty=True))
        replaced = self.service.replace(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=document(empty=True, execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE),
            timestamp=LATER,
            **ORIGIN,
        ).record
        self.assertEqual(
            [event.payload["execution_profile"] for event in self.events.list_events()],
            [FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE],
        )
        with closing(connect_database(self.path)) as reopened:
            self.assertEqual(
                SQLiteSequentialAgentRunCompositionPresetStore(reopened).get(PRESET), replaced
            )
        # The projection is repairable; the canonical selection, even when no
        # binding exists from which to infer a mode, controls reconstruction.
        self.connection.execute(
            "UPDATE agent_run_sequential_composition_presets SET function_tool_execution_profile = ?",
            (FUNCTION_TOOLS_PROFILE,),
        )
        self.assertEqual(self.rebuild(), replaced)
        self.assertEqual(
            preset_result(self.store.get(PRESET)).execution_profile,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        )

    def test_missing_foreign_or_invalid_execution_profile_is_never_inferred(self):
        for value in (
            None,
            True,
            [],
            "model.infer.tools.v1",
            "agent.run.sequential.trusted_host.v1",
        ):
            with (
                self.subTest(profile=value),
                self.assertRaises(SequentialAgentRunCompositionPresetValidationError),
            ):
                document(execution_profile=value)
        created = self.create()
        self.connection.execute(
            "UPDATE agent_run_sequential_composition_presets SET function_tool_execution_profile = NULL"
        )
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            self.store.get(PRESET)
        self.assertEqual(self.rebuild(), created)

    def test_complete_replace_can_explicitly_clear_tools_without_changing_legacy_default(self):
        legacy = self.service.create(
            preset_id=LEGACY,
            document=_document_v5(display_name="Default", selection_digit="b"),
            timestamp=TIME,
            **ORIGIN,
        ).record
        self.service.set_default(
            preset_id=LEGACY, expected_revision=legacy.revision, timestamp=TIME, **ORIGIN
        )
        before = self.store.get_default()
        created = self.create()
        replaced = self.service.replace(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=document(empty=True),
            timestamp=LATER,
            **ORIGIN,
        ).record
        self.assertEqual(replaced.document.function_tool_bindings.bindings, ())
        self.assertEqual(
            self.connection.execute(
                "SELECT * FROM agent_run_function_tool_preset_bindings"
            ).fetchall(),
            [],
        )
        self.assertEqual(self.store.get_default(), before)
        self.assertEqual(
            sequential_preset_family(replaced.document),
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        )

    def test_creation_idempotency_and_stale_replace_preserve_canonical_events(self):
        created = self.create()
        self.assertFalse(
            self.service.create(
                preset_id=PRESET, document=document(), timestamp=TIME, **ORIGIN
            ).changed
        )
        changed = self.service.replace(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=replace(document(), display_name="Renamed"),
            timestamp=LATER,
            **ORIGIN,
        ).record
        count = len(self.events.list_events())
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.replace(
                preset_id=PRESET,
                expected_revision=created.revision,
                document=document(empty=True),
                timestamp=LATER,
                **ORIGIN,
            )
        self.assertEqual(self.store.get(PRESET), changed)
        self.assertEqual(len(self.events.list_events()), count)

    def test_nonterminal_revision_blocks_replacement_and_deletion(self):
        created = self.create()
        self.in_use = True
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.replace(
                preset_id=PRESET,
                expected_revision=created.revision,
                document=document(empty=True),
                timestamp=LATER,
                **ORIGIN,
            )
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.delete(
                preset_id=PRESET, expected_revision=created.revision, timestamp=LATER, **ORIGIN
            )
        self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(len(self.events.list_events()), 1)

    def test_agent_default_supports_tools_but_family_upgrade_must_be_explicit(self):
        created = self.create()
        self.service.set_default(
            preset_id=PRESET, expected_revision=created.revision, timestamp=TIME, **ORIGIN
        )
        self.assertEqual(self.store.get_default().preset_id, PRESET)
        legacy = self.service.create(
            preset_id=LEGACY,
            document=_document_v5(display_name="Old", selection_digit="b"),
            timestamp=TIME,
            **ORIGIN,
        ).record
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.replace(
                preset_id=LEGACY,
                expected_revision=legacy.revision,
                document=document(),
                timestamp=LATER,
                **ORIGIN,
            )
        self.assertEqual(self.store.get_default().preset_id, PRESET)

    def test_add_tools_keeps_identity_and_default_across_edit_reopen_and_replay(self):
        created = self.create(_document_v5(display_name="Existing agent", selection_digit="a"))
        self.service.set_default(
            preset_id=PRESET, expected_revision=created.revision, timestamp=TIME, **ORIGIN
        )
        upgraded = self.service.replace_family(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=document(),
            timestamp=LATER,
            **ORIGIN,
        ).record
        self.assertEqual(upgraded.created_at, created.created_at)
        self.assertEqual(upgraded.preset_id, created.preset_id)
        self.assertEqual(self.store.get_default().preset_revision, upgraded.revision)
        self.assertEqual(self.rebuild(), upgraded)
        changed = self.service.replace(
            preset_id=PRESET,
            expected_revision=upgraded.revision,
            document=document(empty=True),
            timestamp=LATER,
            **ORIGIN,
        ).record
        self.assertEqual(self.store.get_default().preset_revision, changed.revision)
        default = self.store.get_default()
        events = self.events.list_events()
        self.assertEqual(self.rebuild(), changed)
        self.assertEqual(self.store.get_default(), default)
        self.assertEqual(self.events.list_events(), events)
        with closing(connect_database(self.path)) as reopened:
            store = SQLiteSequentialAgentRunCompositionPresetStore(reopened, legacy_only=True)
            self.assertEqual(store.get_default(), default)
        self.service.delete(
            preset_id=PRESET, expected_revision=changed.revision, timestamp=LATER, **ORIGIN
        )
        self.assertIsNone(self.store.get_default())
        self.assertEqual(self.rebuild().status.value, "deleted")

    def test_tool_upgrade_rejects_active_runs_stale_revisions_and_rolls_back_failed_event(self):
        created = self.create(_document_v5(display_name="Existing agent", selection_digit="a"))
        self.service.set_default(
            preset_id=PRESET, expected_revision=created.revision, timestamp=TIME, **ORIGIN
        )
        before_default, before_events = self.store.get_default(), self.events.list_events()
        arguments = dict(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=document(),
            timestamp=LATER,
            **ORIGIN,
        )
        self.in_use = True
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.replace_family(**arguments)
        self.in_use = False
        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
            self.service.replace_family(**(arguments | {"expected_revision": "rev_" + "f" * 32}))
        with (
            patch.object(self.events, "append", side_effect=RuntimeError("event failed")),
            self.assertRaises(RuntimeError),
        ):
            self.service.replace_family(**arguments)
        self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(self.store.get_default(), before_default)
        self.assertEqual(self.events.list_events(), before_events)

    def test_tombstone_retains_exact_tool_intent_and_cannot_be_recreated(self):
        created = self.create()
        deleted = self.service.delete(
            preset_id=PRESET, expected_revision=created.revision, timestamp=LATER, **ORIGIN
        ).record
        self.assertEqual(deleted.status.value, "deleted")
        self.assertEqual(deleted.document, created.document)
        self.assertEqual(
            self.store.list_records(limit=10, after_preset_id=None, include_deleted=False), ()
        )
        self.assertEqual(self.store.get(PRESET), deleted)
        with self.assertRaises(SequentialAgentRunCompositionPresetDeleted):
            self.create()

    def test_projection_failure_rolls_back_the_event_and_creates_no_profile(self):
        with (
            patch.object(self.store, "create", side_effect=RuntimeError("fixture failed")),
            self.assertRaises(RuntimeError),
        ):
            self.create()
        self.assertEqual(self.events.list_events(), ())
        self.assertIsNone(self.store.get(PRESET))

    def test_corrupted_binding_root_fails_read_and_sql_prevents_missing_bindings(self):
        self.create()
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE agent_run_sequential_composition_presets "
                "SET function_tool_binding_set_digest = NULL WHERE preset_id = ?",
                (PRESET,),
            )
        self.connection.execute(
            "UPDATE agent_run_sequential_composition_presets "
            "SET function_tool_binding_set_digest = ? WHERE preset_id = ?",
            ("sha256:" + "f" * 64, PRESET),
        )
        with self.assertRaises(ValueError):
            self.store.get(PRESET)

    def test_normalized_rows_follow_revision_and_restore_exact_order_from_events(self):
        first = SavedToolBinding(typed_binding_payload())
        second_payload = typed_binding_payload() | {
            "binding_id": "00000000-0000-4000-8000-000000000002",
            "ordinal": 2,
            "projection_id": "notes.list.second.v1",
        }
        second_payload["definition_digest"] = AgentToolDefinition.create(
            tool_alias="tool_0002",
            public_name=second_payload["public_name"],
            public_description=second_payload["public_description"],
            arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                second_payload["arguments_schema_canonical_json"]
            ),
        ).payload["definition_digest"]
        second = SavedToolBinding(second_payload)
        created = self.create(
            replace(document(), function_tool_bindings=SavedToolBindingSet((first, second)))
        )
        changed = self.service.replace(
            preset_id=PRESET,
            expected_revision=created.revision,
            document=replace(created.document, display_name="Exact tools"),
            timestamp=LATER,
            **ORIGIN,
        ).record
        rows = self.connection.execute(
            "SELECT preset_revision, ordinal, binding_digest "
            "FROM agent_run_function_tool_preset_bindings ORDER BY ordinal"
        ).fetchall()
        self.assertEqual(
            [tuple(row) for row in rows],
            [(changed.revision, 1, first.digest), (changed.revision, 2, second.digest)],
        )
        events = self.events.list_events()
        self.connection.execute("DELETE FROM agent_run_function_tool_preset_bindings")
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            self.store.get(PRESET)
        self.assertEqual(self.rebuild(), changed)
        self.assertEqual(self.rebuild(), changed)
        self.assertEqual(self.events.list_events(), events)

    def test_replay_restores_missing_tombstone_and_preserves_unrelated_default(self):
        legacy = self.service.create(
            preset_id=LEGACY,
            document=_document_v5(display_name="Legacy", selection_digit="b"),
            timestamp=TIME,
            **ORIGIN,
        ).record
        self.service.set_default(
            preset_id=LEGACY, expected_revision=legacy.revision, timestamp=TIME, **ORIGIN
        )
        default = self.store.get_default()
        created = self.create()
        deleted = self.service.delete(
            preset_id=PRESET, expected_revision=created.revision, timestamp=LATER, **ORIGIN
        ).record
        events = self.events.list_events()
        self.connection.execute(
            "DELETE FROM agent_run_sequential_composition_presets WHERE preset_id = ?", (PRESET,)
        )
        self.assertEqual(self.rebuild(), deleted)
        self.assertEqual(self.store.get_default(), default)
        self.assertEqual(self.store.get(LEGACY), legacy)
        self.assertEqual(self.events.list_events(), events)
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            self.rebuild(LEGACY)
        self.assertEqual(self.store.get_default(), default)

    def test_duplicate_and_malformed_events_cannot_replace_a_projection(self):
        cases = (
            (SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE, {}),
            (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                {
                    "function_tool_binding_set_digest": "sha256:" + "f" * 64,
                },
            ),
            (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                {
                    "unknown_field": "untrusted",
                },
            ),
            (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                {
                    "created_at": LATER,
                },
            ),
        )
        for index, (event_type, changes) in enumerate(cases, start=3):
            with self.subTest(index=index):
                preset_id = "preset_" + str(index) * 32
                created = self.service.create(
                    preset_id=preset_id, document=document(), timestamp=TIME, **ORIGIN
                ).record
                event = self.events.list_events()[-1]
                payload = dict(event.payload)
                if event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE:
                    payload.update(revision="rev_" + "e" * 32, updated_at=LATER)
                self.events.append(
                    event_type=event_type,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=payload | changes,
                )
                with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                    self.rebuild(preset_id)
                self.assertEqual(self.store._get_projection(preset_id), created)
                with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                    self.store.get(preset_id)

    def test_replay_requires_creation_predecessor_and_active_transaction(self):
        self.create()
        event = self.events.list_events()[0]
        missing_id = "preset_" + "f" * 32
        self.events.append(
            event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=dict(event.payload) | {"preset_id": missing_id},
        )
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            self.rebuild(missing_id)
        self.assertIsNone(self.store._get_projection(missing_id))
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            self.store.get(missing_id)
        with self.transactions.transaction() as scope:
            pass
        with self.assertRaises(TransactionScopeError):
            rebuild_function_tool_preset(
                self.connection, transactions=self.transactions, scope=scope, preset_id=PRESET
            )

    def test_binding_write_failure_rolls_back_parent_children_and_event(self):
        created = self.create()
        events = self.events.list_events()
        self.connection.execute(
            """CREATE TEMP TRIGGER fixture_binding_failure BEFORE INSERT ON
               agent_run_function_tool_preset_bindings BEGIN
               SELECT RAISE(ABORT, 'fixture_binding_failure'); END"""
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.replace(
                preset_id=PRESET,
                expected_revision=created.revision,
                document=replace(document(), display_name="Fail save"),
                timestamp=LATER,
                **ORIGIN,
            )
        self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(self.events.list_events(), events)

    def test_legacy_registry_filters_before_pagination_and_rejects_new_family_mutations(self):
        created = self.create()
        legacy = self.service.create(
            preset_id=LEGACY,
            document=_document_v5(display_name="Old", selection_digit="b"),
            timestamp=TIME,
            **ORIGIN,
        ).record
        old_store = SQLiteSequentialAgentRunCompositionPresetStore(
            self.connection, legacy_only=True
        )
        self.assertIsNone(old_store.get(PRESET))
        self.assertEqual(
            old_store.list_records(limit=1, after_preset_id=None, include_deleted=False), (legacy,)
        )
        with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
            old_store.mark_deleted(preset_id=PRESET, revision="rev_" + "c" * 32, timestamp=LATER)
        default = self.service.set_default(
            preset_id=PRESET, expected_revision=created.revision, timestamp=TIME, **ORIGIN
        ).default
        self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(old_store.get_default(), default)

    def test_legacy_application_queries_and_delete_keep_new_family_private(self):
        from tests.support.substrate.home import initialized_home

        self.connection.close()
        self.home = initialized_home(Path(self.temp.name) / "selected")
        self.path = self.home / "data" / "branespace.sqlite3"
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.store = SQLiteSequentialAgentRunCompositionPresetStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.service = SequentialAgentRunCompositionPresetService(
            presets=self.store,
            events=self.events,
            transactions=self.transactions,
            revision_use=SimpleNamespace(has_nonterminal_for_preset_revision=lambda **_: False),
        )
        created = self.create()
        legacy = self.service.create(
            preset_id=LEGACY,
            document=_document_v5(display_name="Old", selection_digit="b"),
            timestamp=TIME,
            **ORIGIN,
        ).record
        page = list_sequential_agent_run_composition_presets(home=self.home, limit=1)
        self.assertEqual([item.preset_id for item in page.presets], [LEGACY])
        self.assertIsNone(page.next_after_preset_id)
        with self.assertRaises(SequentialAgentRunCompositionPresetQueryNotFound):
            get_sequential_agent_run_composition_preset(home=self.home, preset_id=PRESET)
        with self.assertRaises(SequentialAgentRunCompositionPresetCommandError):
            delete_sequential_agent_run_composition_preset(
                home=self.home, preset_id=PRESET, expected_revision=created.revision, **ORIGIN
            )
        self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(self.store.get(LEGACY), legacy)

    def test_failed_rebuild_restores_previous_projection_inside_callers_transaction(self):
        created = self.create()
        events = self.events.list_events()
        self.connection.execute(
            """CREATE TEMP TRIGGER fixture_rebuild_failure BEFORE INSERT ON
               agent_run_function_tool_preset_bindings BEGIN
               SELECT RAISE(ABORT, 'fixture_rebuild_failure'); END"""
        )
        with self.transactions.transaction() as scope:
            with self.assertRaises(sqlite3.IntegrityError):
                rebuild_function_tool_preset(
                    self.connection, transactions=self.transactions, scope=scope, preset_id=PRESET
                )
            self.assertEqual(self.store.get(PRESET), created)
        self.assertEqual(self.events.list_events(), events)
