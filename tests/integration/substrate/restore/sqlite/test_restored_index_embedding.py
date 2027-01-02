"""A restored index can retain a different text scope under the same model name."""

import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import product
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.commands.agentic import agents
from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations.messages import commands as message_commands
from branespace.app.services.models.embedding import authority_commands
from branespace.app.services.relevance.runtime import restored_embedding
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore


def _canonical_message(case, conversation, text):
    content = message_commands.prepare_text_blocks_content((text,))
    with case.storage.session() as db, db.transaction() as scope:
        msg = message_commands.record_message_graph_in_current_transaction(
            registry=message_commands.registry_for(db),
            scope=scope,
            conversation_id=conversation,
            content=content,
            content_store=db.structured_content,
            actor_id=case.principal.principal_id,
        )
        db.events.append(
            event_type="kernel.conversation.turn.accepted",
            source="kernel.conversation.runtime",
            actor_id=case.principal.principal_id,
            payload={
                "conversation_id": conversation,
                "turn_id": str(uuid4()),
                "submitted_message_id": msg.message_id,
                "submitted_content_object_id": content.object_id.value,
            },
        )


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class RestoredIndexEmbeddingTests(unittest.TestCase):
    def test_wrong_origin_rejected_before_loading(self):
        with patch.object(restored_embedding, "load_and_mount_plugin_runtime") as load:
            with self.assertRaises(authority_commands.ModelEmbeddingAuthorityCommandError):
                restored_embedding.revoke_restored_index_embedding(
                    home=None,
                    storage_provider=object(),
                    caller_plugin_id=planner.VECTOR,
                    provider_id="test",
                    model_id="test",
                    command_origin="local.http",
                    plugin_source_roots=(),
                    actor_id=None,
                    source_plugin_id=planner.MESSAGE_SOURCE_PLUGIN_ID,
                    confirm=lambda review: self.fail("unexpected confirmation"),
                )
            load.assert_not_called()

    def test_inspection_requires_local_origin(self):
        with self.assertRaises(authority_commands.ModelEmbeddingAuthorityCommandError):
            authority_commands.inspect_model_embedding_authority(
                home=None,
                storage_provider=self,
                caller_plugin_id=planner.VECTOR,
                authority_scope_digest="sha256:" + "a" * 64,
                command_origin="local.http",
            )

    def test_digest_cannot_select_an_action(self):
        for command, action in product(("model-embedding", "model-inference"), ("revoke", "grant")):
            with (
                self.subTest(command=command, action=action),
                redirect_stderr(StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit) as failure:
                    main(
                        [
                            command,
                            "authority",
                            action,
                            "--caller-plugin-id",
                            planner.VECTOR,
                            "--provider-id",
                            "test",
                            "--model-id",
                            "test",
                            "--authority-scope-digest",
                            "invalid-review-input",
                        ]
                    )
                self.assertEqual(failure.exception.code, 2)
                self.assertNotIn("invalid-review-input", errors.getvalue())

    def check_stale_review(self, case, flags, confirm):
        changed = []

        def resave(**_):
            changed.append(
                planner.replace_plugin_settings(
                    home=case.home,
                    plugin_source_roots=(case.catalog,),
                    plugin_id=planner.VECTOR,
                    settings=case.settings.settings,
                    expected_revision=case.settings.revision,
                    command_origin="local.cli",
                    storage_provider=case.storage,
                )
            )
            return True

        confirm.side_effect = resave
        with patch.object(restored_embedding, "_apply") as write:
            self.assertEqual(main(flags), 1)
            write.assert_not_called()
        self.assertEqual(len(changed), 1)
        confirm.side_effect = None

    def check_unknown_on_cleanup_failure(self, case, flags):
        stop = type(case.mounted).stop

        async def fail_after_stop(runtime):
            await stop(runtime)
            raise RuntimeError("unavailable cleanup detail")

        with (
            patch.object(type(case.mounted), "stop", fail_after_stop),
            patch.object(
                restored_embedding, "_apply", side_effect=TransactionCommitOutcomeUnknownError()
            ) as write,
            redirect_stderr(StringIO()) as errors,
        ):
            self.assertEqual(main(flags), 1)
            write.assert_called_once()
            self.assertIn("outcome is unknown", errors.getvalue())
            self.assertNotIn("cleanup detail", errors.getvalue())

    def test_only_reviewed_historical_text_scope_is_revoked(self):
        host = restore.SQLitePersonalRestoreTests()
        self.addCleanup(host.doCleanups)
        host.setUp()
        case = retrieval.SQLiteSelectedRetrievalTests()
        self.addCleanup(case.doCleanups)
        case.home = host.home
        case.storage = host.selected.conversation_storage()
        case.message = lambda conversation, *, text: _canonical_message(case, conversation, text)
        case.prepare(text_only_source=True)
        case.bind_client()
        authorization = case.authorize()
        service = case.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        case.finish(service, authorization)
        host.create()
        host.apply(host.prepare())
        case.storage = self.enterContext(select_core_storage(host.home)).conversation_storage()
        case.upgrade_model()
        owner = case.composition.maintenance_authorization_ceremony
        source = planner.MESSAGE_SOURCE_PLUGIN_ID
        (route,) = owner.inspect(source_plugin_ids=frozenset({source})).routes
        permission = route.embedding_permission
        self.assertIsNotNone(permission.compatible_promoted_generation)
        params = dict(
            home=case.home,
            storage_provider=case.storage,
            plugin_source_roots=(case.catalog,),
            caller_plugin_id=planner.VECTOR,
            provider_id=planner.embedding.FIXTURE_PROVIDER_ID,
            model_id=planner.embedding.FIXTURE_MODEL_ID,
        )
        native = authority_commands.grant_model_embedding_authority(
            **params, command_origin="local.cli"
        )
        self.assertNotEqual(native.authority_scope_digest, permission.authority_scope.digest)

        def row(digest):
            with case.storage.session(readonly=True) as db, db.read_snapshot():
                return db.scoped_permissions.get_current_with_event_revision(
                    caller_plugin_id=permission.caller_plugin_id,
                    capability_name="model.embed",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=permission.authority_scope.schema_id,
                    authority_scope_digest=digest,
                )

        prior = row(permission.authority_scope.digest)
        current = row(native.authority_scope_digest)

        def inspect(digest, status=None, revision=None, caller=planner.VECTOR):
            args = [
                "model-embedding",
                "authority",
                "inspect",
                "--home",
                str(host.home),
                "--caller-plugin-id",
                caller,
                "--authority-scope-digest",
                digest,
            ]
            with (
                patch.object(restored_embedding, "load_and_mount_plugin_runtime") as mount,
                patch.object(authority_commands, "derive_model_embedding_authority") as derive,
                redirect_stdout(StringIO()) as text,
                redirect_stderr(StringIO()) as errors,
            ):
                self.assertEqual(main(args), int(status is None))
                mount.assert_not_called()
                derive.assert_not_called()
            if status is None:
                self.assertEqual(text.getvalue(), "")
                self.assertNotIn(digest, errors.getvalue())
                return
            self.assertEqual(errors.getvalue(), "")
            self.assertEqual(
                text.getvalue().splitlines(),
                [
                    f"app_home: {host.home}",
                    f"caller_plugin_id: {planner.VECTOR}",
                    f"authority_scope_digest: {digest}",
                    f"event_revision: {revision}",
                    f"status: {status}",
                ],
            )

        inspect(permission.authority_scope.digest, caller="other.caller")
        inspect("invalid-review-input")
        inspect("sha256:" + "a" * 64)
        inspect(native.authority_scope_digest, "active", current[1])
        inspect(permission.authority_scope.digest, "saved_before_restore", prior[1])
        self.assertEqual(row(permission.authority_scope.digest), prior)
        self.assertEqual(row(native.authority_scope_digest), current)
        flags = [
            "model-embedding",
            "authority",
            "revoke",
            "--home",
            str(host.home),
            "--plugin-source-root",
            str(case.catalog),
            "--caller-plugin-id",
            planner.VECTOR,
            "--provider-id",
            native.provider_id,
            "--model-id",
            native.model_id,
            "--restored-index-source",
            source,
        ]
        with (
            patch.object(agents, "open_local_computer_execution_controlling_terminal") as terminal,
            redirect_stdout(StringIO()) as output,
            redirect_stderr(StringIO()),
        ):
            confirm = terminal.return_value.__enter__.return_value.present_and_confirm_prepared
            with patch(
                "branespace.app.services.relevance.runtime.embedding_plans.resolve_projection_embedding_binding"
            ) as resolve:
                self.assertEqual(main([*flags[:-3], "other-model", *flags[-2:]]), 1)
                resolve.assert_not_called()
                terminal.assert_not_called()
            confirm.return_value = False
            self.assertEqual(main(flags), 1)
            self.assertEqual(row(permission.authority_scope.digest), prior)
            self.assertEqual(row(native.authority_scope_digest), current)
            display = confirm.call_args.kwargs["display_bytes"]
            self.assertIn(permission.authority_scope.digest.encode(), display)
            self.assertIn(source.encode(), display)
            self.assertIn(confirm.call_args.kwargs["expected_phrase"], display)
            self.assertNotIn(native.authority_scope_digest.encode(), display)
            self.assertIn(b"shared", display)
            self.check_stale_review(case, flags, confirm)
            self.assertEqual(row(permission.authority_scope.digest), prior)
            self.assertEqual(row(native.authority_scope_digest), current)
            confirm.return_value = True
            self.check_unknown_on_cleanup_failure(case, flags)
            confirm.reset_mock()
            self.assertEqual(main(flags), 0)
            self.assertIn(permission.authority_scope.digest, output.getvalue())
            revoked = row(permission.authority_scope.digest)
            self.assertIs(revoked[0].status, ScopedPermissionGrantStatus.REVOKED)
            self.assertGreater(revoked[1], prior[1])
            inspect(permission.authority_scope.digest, "revoked", revoked[1])
            self.assertEqual(main(flags), 1)
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(row(permission.authority_scope.digest), revoked)
            self.assertEqual(row(native.authority_scope_digest), current)
        self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
