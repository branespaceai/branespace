from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import (
    CONVERSATION_MODEL_TURN_COMMAND,
    CONVERSATION_MODEL_TURN_COMPLETED_REASON,
    ConversationCommandError,
    create_text_message,
    run_conversation_model_turn,
    window_conversation_messages,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_after
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli_fixture
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
    write_stale_core_conversations_manifest,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.substrate.cli import LocalCliTestCase


class ConversationModelTurnTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_runtime_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.agents.conversations.turns.model_turns.resolve_home"
                ) as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                run_conversation_model_turn(
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(Path("/unused"))
                    ),
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    conversation_id="unused-conversation",
                    input_text="unused input",
                    caller_plugin_id="unused.caller",
                    provider_id="unused.provider",
                    model_id="unused.model",
                    command_origin=command_origin,
                )
            resolve_home.assert_not_called()

    def test_successful_turn_appends_user_and_model_output_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="hello turn",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=False,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )
            events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            output_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.model_output_message_id or "",
                limit=10,
            )

        self.assertEqual(result.command_name, CONVERSATION_MODEL_TURN_COMMAND)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.reason, CONVERSATION_MODEL_TURN_COMPLETED_REASON)
        self.assertIsNotNone(result.user_message_id)
        self.assertIsNotNone(result.user_content_object_id)
        self.assertIsNotNone(result.model_invocation_id)
        self.assertEqual(result.selected_provider_id, SCOPED_MODEL_PROVIDER_ID)
        self.assertIsNotNone(result.selected_provider_plugin_id)
        self.assertEqual(result.selected_model_id, "deterministic.echo")
        self.assertIsNotNone(result.terminal_event_id)
        self.assertEqual(result.terminal_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.trace_state, "recorded")
        self.assertIsNotNone(result.trace_event_id)
        self.assertIsNotNone(result.model_output_message_id)
        self.assertIsNotNone(result.output_content_object_id)
        self.assertIsNotNone(result.input_provenance_relation_id)
        self.assertIsNotNone(result.output_provenance_relation_id)
        self.assertEqual(result.output_text_blocks, ())
        self.assertEqual(window.returned_count, 3)
        self.assertEqual(
            message_text_blocks(window),
            ("seed", "hello turn", "scoped: hello turn"),
        )
        self.assertIn(
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
            [event.event_type for event in events],
        )
        self.assertIn(
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            [event.event_type for event in events],
        )
        self.assertIn(
            CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
            [relation.relation_type for relation in output_relations],
        )
        self.assertNotIn("scoped: hello turn", str(result))

    def test_whitespace_only_turn_is_preserved_through_model_invocation(self) -> None:
        input_text = " \n\t "
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text=input_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )
            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, (f"scoped: {input_text}",))
        self.assertEqual(
            message_text_blocks(window),
            ("seed", input_text, f"scoped: {input_text}"),
        )

    def test_authority_denial_appends_no_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="blocked",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_missing_provider_id_fails_before_user_message_append(self) -> None:
        input_text = "implicit provider must not route"
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text=input_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=None,  # type: ignore[arg-type]
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            "conversation model turn pre-admission failed.",
        )
        self.assertIsNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))
        self.assertNotIn(input_text, str(result))

    def test_empty_or_padded_provider_id_fails_before_user_message_append(self) -> None:
        for provider_id in ("", " " + SCOPED_MODEL_PROVIDER_ID):
            with (
                self.subTest(provider_id=provider_id),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as resources,
            ):
                app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
                storage = resources.enter_context(
                    select_core_storage(app_home)
                ).conversation_storage()
                plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
                grant_scoped_model_infer(app_home, model_id="deterministic.echo")
                seed = create_text_message(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    text="seed",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=storage,
                )

                result = run_conversation_model_turn(
                    storage_provider=storage,
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="invalid provider id must not append",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=provider_id,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                window = window_conversation_messages(
                    home=app_home,
                    conversation_id=seed.conversation_id,
                    limit=10,
                    include_content=True,
                    storage_provider=storage,
                )

            self.assertEqual(result.state, "failed")
            self.assertEqual(
                result.reason,
                "conversation model turn pre-admission failed.",
            )
            self.assertIsNone(result.user_message_id)
            self.assertIsNone(result.model_output_message_id)
            self.assertEqual(window.returned_count, 1)
            self.assertEqual(message_text_blocks(window), ("seed",))

    def test_missing_provenance_source_contract_appends_no_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            full_plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            stale_core_source_root = write_stale_core_conversations_manifest(root)
            stale_plugin_source_roots = (stale_core_source_root, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=full_plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable.",
            ):
                run_conversation_model_turn(
                    storage_provider=storage,
                    home=app_home,
                    plugin_source_roots=stale_plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="must not append",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_provider_failure_keeps_user_message_without_output_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(
                Path(tmpdir),
                provider_raises=True,
            )
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="provider fails",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 2)
        self.assertEqual(message_text_blocks(window), ("seed", "provider fails"))

    def test_generated_output_provenance_failure_rolls_back_model_output_message(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            from branespace.data_layer.sqlite.substrate.relations.store import (
                SQLiteRelationStore,
            )

            original_create_relation = SQLiteRelationStore.create_relation

            def fail_generated_relation(
                self: SQLiteRelationStore,
                *,
                relation_id: str,
                relation_type: str,
                participants: object,
                source_event_id: str,
                weight: float = 1.0,
                schema_version: int = 1,
            ) -> object:
                if relation_type == CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE:
                    raise BraneValidationError("forced generated relation failure.")
                return original_create_relation(
                    self,
                    relation_id=relation_id,
                    relation_type=relation_type,
                    participants=participants,  # type: ignore[arg-type]
                    source_event_id=source_event_id,
                    weight=weight,
                    schema_version=schema_version,
                )

            with patch(
                "branespace.data_layer.sqlite.substrate.relations.store.SQLiteRelationStore.create_relation",
                autospec=True,
                side_effect=fail_generated_relation,
            ):
                result = run_conversation_model_turn(
                    storage_provider=storage,
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="relation failure",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            "conversation model turn output message could not be recorded.",
        )
        self.assertIsNotNone(result.user_message_id)
        self.assertEqual(window.returned_count, 2)
        self.assertEqual(message_text_blocks(window), ("seed", "relation failure"))
        self.assertNotIn("scoped: relation failure", message_text_blocks(window))
        self.assertIsNone(result.model_output_message_id)
        self.assertIsNone(result.output_content_object_id)
        self.assertIsNone(result.output_provenance_relation_id)

    def test_reveal_output_returns_text_blocks_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_conversation_model_turn(
                storage_provider=storage,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="hello reveal",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, ("scoped: hello reveal",))


if __name__ == "__main__":
    unittest.main()


class SelectedModelTurnContract:
    def configure_model(self, *, grant=True):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.extensions.management.lifecycle import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.models.model_inference_authority import (
            ModelInferenceAuthorityScope,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.support.models import scoped_authority as fixture

        self.provider = select_core_storage(self.home).conversation_storage()
        self.plugins = self.root / "model-plugins"
        self.calls = self.root / "model-calls"
        fixture.write_scoped_model_provider_fixture(self.plugins, call_log_path=self.calls)
        fixture.write_scoped_model_caller_fixture(self.plugins)
        for plugin_id in (
            fixture.SCOPED_MODEL_PROVIDER_PLUGIN_ID,
            fixture.SCOPED_MODEL_CALLER_PLUGIN_ID,
        ):
            for command in (install_plugin, enable_plugin, activate_plugin):
                arguments = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=self.provider,
                )
                if command is not enable_plugin:
                    arguments["plugin_source_roots"] = (self.plugins,)
                command(**arguments)
        if grant:
            authority = ModelInferenceAuthorityScope.from_parts(
                provider_id=fixture.SCOPED_MODEL_PROVIDER_ID,
                provider_plugin_id=fixture.SCOPED_MODEL_PROVIDER_PLUGIN_ID,
                provider_class=fixture.SCOPED_MODEL_PROVIDER_CLASS,
                model_id="deterministic.echo",
                data_egress_class=fixture.SCOPED_MODEL_DATA_EGRESS_CLASS,
                connection_type_id=fixture.SCOPED_MODEL_CONNECTION_TYPE_ID,
            )
            with self.provider.session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                ).grant(
                    caller_plugin_id=fixture.SCOPED_MODEL_CALLER_PLUGIN_ID,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.owner",
                )

    def seed(self):
        from json import loads

        code, output, error = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(self.home),
                "--plugin-source-root",
                str(CONVERSATION_PLUGIN_SOURCE_ROOT),
                "--text",
                "private seed",
            ]
        )
        self.assertEqual(code, 0, output + error)
        return loads(output)

    def model_command(self, conversation_id, *, context=False, reveal=False):
        args = (
            ["conversations", "context-model-turn"] if context else ["conversations", "model-turn"]
        )
        args += [
            conversation_id,
            "--home",
            str(self.home),
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--plugin-source-root",
            str(self.plugins),
            "--text",
            "private question",
            "--caller-plugin-id",
            SCOPED_MODEL_CALLER_PLUGIN_ID,
            "--provider-id",
            SCOPED_MODEL_PROVIDER_ID,
            "--model-id",
            "deterministic.echo",
        ]
        if reveal:
            args += ["--reveal-output"]
        return self.run_cli(args)

    def test_cli_model_and_context_turn_record_selected_private_history(self):
        from json import loads

        self.configure_model()
        for context in (False, True):
            with self.subTest(context=context):
                created = self.seed()
                code, output, error = self.model_command(
                    created["conversation_id"], context=context
                )
                self.assertEqual(code, 0, output + error)
                result = loads(output)
                self.assertEqual(result["state"], "succeeded")
                self.assertNotIn("private question", output + error)
                history = window_conversation_messages(
                    home=self.home,
                    storage_provider=self.provider,
                    conversation_id=created["conversation_id"],
                    limit=10,
                    include_content=True,
                )
                self.assertEqual(history.returned_count, 3)
                expected = (
                    "scoped: private seed private question"
                    if context
                    else "scoped: private question"
                )
                self.assertEqual(
                    message_text_blocks(history), ("private seed", "private question", expected)
                )
                code, metadata, error = self.run_cli(
                    [
                        "conversations",
                        "provenance",
                        "invocation",
                        result["terminal_event_id"],
                        "--home",
                        str(self.home),
                    ]
                )
                self.assertEqual((code, error), (0, ""), metadata + error)
                provenance = loads(metadata)
                self.assertIsNone(provenance["database_error"])
                message_ids = {
                    result["submitted_message_id" if context else "user_message_id"],
                    result["model_output_message_id"],
                }
                if context:
                    message_ids.add(created["message_id"])
                self.assertEqual(
                    {relation["message_id"] for relation in provenance["relations"]}, message_ids
                )
                self.assertNotIn("private question", metadata)
                code, metadata, error = self.run_cli(
                    [
                        "conversations",
                        "provenance",
                        "message",
                        result["model_output_message_id"],
                        "--home",
                        str(self.home),
                    ]
                )
                self.assertEqual((code, error), (0, ""), metadata + error)
                self.assertEqual(
                    loads(metadata)["relations"][0]["terminal_event_id"],
                    result["terminal_event_id"],
                )
                self.assertNotIn("private question", metadata)
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    terminal = session.events.get_event(result["terminal_event_id"])
                    self.assertEqual(terminal.event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
                    self.assertNotIn("private question", str(terminal.payload))
                    self.assertIsNotNone(
                        session.relations.get_relation(result["output_provenance_relation_id"])
                    )
        self.assertEqual(self.calls.read_text(), "called\ncalled\n")

    def test_duplicate_canonical_terminal_facts_withhold_output_without_reexecution(self):
        from json import loads

        from branespace.app.services.agents.conversations.turns import (
            context_model_turns as service,
        )

        self.configure_model()
        created = self.seed()
        invoke = service.invoke_prepared_model_inference_provider

        def duplicate_terminal(prepared):
            result = invoke(prepared)
            with self.provider.session() as session, session.transaction() as scope:
                session.require_participants(scope)
                events = session.events.list_events_by_type(
                    event_types=(MODEL_INVOCATION_COMPLETED_EVENT_TYPE,),
                    invocation_id=result.request_envelope.invocation_id,
                )
                self.assertEqual(len(events), 1)
                event = events[0]
                session.events.append(
                    event_type=event.event_type,
                    actor_id=event.actor_id,
                    source=event.source,
                    payload=event.payload,
                )
            return result

        with (
            patch.object(
                service, "invoke_prepared_model_inference_provider", side_effect=duplicate_terminal
            ),
            patch.object(
                self, "run_cli", side_effect=lambda args: LocalCliTestCase.run_cli(self, args)
            ),
        ):
            code, output, error = self.model_command(
                created["conversation_id"], context=True, reveal=True
            )
        self.assertEqual(code, 1)
        result = loads(output)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["model_output_message_id"])
        self.assertIsNone(result["terminal_event_id"])
        self.assertEqual(result["output_text_blocks"], [])
        self.assertNotIn("private question", output + error)
        self.assertEqual(self.calls.read_text(), "called\n")
        window = window_conversation_messages(
            home=self.home,
            storage_provider=self.provider,
            conversation_id=created["conversation_id"],
            include_content=True,
        )
        self.assertEqual(message_text_blocks(window), ("private seed", "private question"))

    def selected_provider(self):
        return self.provider

    def test_missing_grant_denies_both_modes_without_message_or_model_call(self):
        self.configure_model(grant=False)
        created = self.seed()
        for context in (False, True):
            code, output, error = self.model_command(created["conversation_id"], context=context)
            self.assertEqual(code, 1)
            self.assertNotIn("private question", output + error)
        self.assertFalse(self.calls.exists())
        window = window_conversation_messages(
            home=self.home,
            storage_provider=self.provider,
            conversation_id=created["conversation_id"],
            include_content=True,
        )
        self.assertEqual(message_text_blocks(window), ("private seed",))

    def test_foreign_conversation_denies_before_context_or_model_dispatch(self):
        self.configure_model()
        _, conversation, _ = cli_fixture.SelectedConversationCliContract.foreign_conversation(self)
        for context in (False, True):
            code, output, error = self.model_command(conversation, context=context, reveal=True)
            self.assertEqual(code, 1)
            self.assertEqual(output, "")
            self.assertNotIn("foreign private content", error)
        self.assertFalse(self.calls.exists())

    def faulted_command(self, *, fault, context=False):
        from contextlib import contextmanager
        from types import SimpleNamespace

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.events import EventReadError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self.configure_model()
        created = self.seed()
        provider = self.provider
        writes = []

        class InterruptedProvider:
            def __getattr__(self, name):
                return getattr(provider, name)

            def runtime_session(self, *, readonly=False):
                return self.session(readonly=readonly)

            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original = session.transaction
                    original_events = session.events.list_events_by_type
                    if fault == "terminal_read":

                        def read_events(**values):
                            if values.get("after_sequence") is not None and values.get(
                                "invocation_id"
                            ):
                                raise EventReadError("private read diagnostic")
                            return original_events(**values)

                        session.events.list_events_by_type = read_events

                    @contextmanager
                    def transaction():
                        wrote_message = False
                        with original() as scope:
                            head = session.events.head_sequence()
                            yield scope
                            wrote_message = any(
                                e.payload.get("brane_type") == "core.message"
                                for e in original_events(
                                    event_types=("kernel.brane.created",), after_sequence=head
                                )
                            )
                            if wrote_message:
                                writes.append(True)
                                if fault == "rollback":
                                    raise ConversationStorageError("private rollback diagnostic")
                        target = 1 if fault == "input_ack" else 2 if fault == "output_ack" else 0
                        if wrote_message and len(writes) == target:
                            raise TransactionCommitOutcomeUnknownError("private commit diagnostic")

                    session.transaction = transaction
                    yield session

        with (
            patch(
                "branespace.app.cli.main.select_core_storage",
                return_value=SimpleNamespace(conversation_storage=lambda: InterruptedProvider()),
            ),
            patch.object(
                self, "run_cli", side_effect=lambda args: LocalCliTestCase.run_cli(self, args)
            ),
        ):
            code, output, error = self.model_command(
                created["conversation_id"], context=context, reveal=True
            )
        self.assertEqual(code, 1, output + error)
        self.assertNotIn("private commit diagnostic", output + error)
        self.assertNotIn("private read diagnostic", output + error)
        self.assertNotIn("private question", output + error)
        window = window_conversation_messages(
            home=self.home,
            storage_provider=provider,
            conversation_id=created["conversation_id"],
            include_content=True,
        )
        if fault in ("input_ack", "output_ack"):
            self.assertEqual(output, "")
            self.assertIn("unconfirmed", error)
        if fault in ("rollback", "input_ack"):
            self.assertFalse(self.calls.exists())
            self.assertEqual(window.returned_count, 1 if fault == "rollback" else 2)
        else:
            self.assertEqual(self.calls.read_text(), "called\n")
            self.assertEqual(window.returned_count, 3 if fault == "output_ack" else 2)
        self.assertEqual(len(writes), 2 if fault == "output_ack" else 1)

    def test_confirmed_input_rollback_prevents_model_dispatch(self):
        self.faulted_command(fault="rollback")

    def test_lost_input_commit_acknowledgement_prevents_model_dispatch(self):
        self.faulted_command(fault="input_ack")

    def test_lost_output_commit_acknowledgement_never_repeats_model_or_discloses_output(self):
        self.faulted_command(fault="output_ack", context=True)

    def test_terminal_read_failure_preserves_one_model_call_without_output(self):
        self.faulted_command(fault="terminal_read", context=True)


class SQLiteSelectedModelTurnTests(SelectedModelTurnContract, LocalCliTestCase):
    setUp = cli_fixture.SQLiteSelectedConversationCliTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedModelTurnTests(
    SelectedModelTurnContract, cli_fixture.PostgreSQLTLSFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    run_cli = cli_fixture.PostgreSQLSelectedConversationCliTests.run_cli
