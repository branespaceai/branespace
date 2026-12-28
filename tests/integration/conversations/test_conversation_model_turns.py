from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.conversations import (
    run_conversation_model_turn,
    window_conversation_messages,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
)
from tests.integration.conversations.fixtures import (
    content_window,
    model_turn_home,
)
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli_fixture
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
)
from tests.support.substrate.cli import LocalCliTestCase


def _run_echo_turn(
    home, storage, roots, conversation_id, text, *, provider_id=SCOPED_MODEL_PROVIDER_ID, **options
):
    return run_conversation_model_turn(
        home=home,
        storage_provider=storage,
        plugin_source_roots=roots,
        conversation_id=conversation_id,
        input_text=text,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        provider_id=provider_id,
        model_id="deterministic.echo",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        **options,
    )


class ConversationModelTurnTests(unittest.TestCase):
    def _assert_provider_rejected(self, provider_id, text, **options):
        with model_turn_home("seed") as (home, storage, roots, seed):
            result = _run_echo_turn(
                home, storage, roots, seed.conversation_id, text, provider_id=provider_id, **options
            )
            window = content_window(home, storage, seed.conversation_id)

        self.assertEqual(result.state, "failed")
        self.assertEqual(result.reason, "conversation model turn pre-admission failed.")
        self.assertIsNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))
        self.assertNotIn(text, str(result))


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

        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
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
                "branespace.app.cli.main.storage.conversation_storage",
                return_value=InterruptedProvider(),
            ) as intercepted,
            patch.object(
                self, "run_cli", side_effect=lambda args: LocalCliTestCase.run_cli(self, args)
            ),
        ):
            code, output, error = self.model_command(
                created["conversation_id"], context=context, reveal=True
            )
        intercepted.assert_called_once()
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
    SelectedModelTurnContract, PostgreSQLSelectedCliFixture, unittest.TestCase
):
    pass
