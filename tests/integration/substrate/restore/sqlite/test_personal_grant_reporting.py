"""Grant commands cannot report a historical no-op as current."""

import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from tests.integration.substrate.persistence.test_connection_authority_commands import (
    ConnectionAuthorityContract,
)
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.support.plugins import lifecycle


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalGrantReportingTests(unittest.TestCase):
    activate = ConnectionAuthorityContract.activate
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.provider = self.selected.conversation_storage()

    def changes(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(
                (event.id, event.event_type, event.sequence)
                for event in session.events.list_events()
                if event.event_type
                in {SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE}
            )

    def check_cli(self, command, **arguments):
        flags = [
            "--home",
            str(self.home),
            "--plugin-source-root",
            str(arguments["plugin_source_roots"][0]),
        ]
        for field in (
            "caller_plugin_id",
            "model_id",
            "agent_provider_id",
            "model_provider_id",
            "provider_id",
        ):
            if field in arguments:
                flags.extend(("--" + field.replace("_", "-"), arguments[field]))

        def run(action, expected=0):
            output, error = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                result = main([command, "authority", action, *flags])
            self.assertEqual(result, expected)
            if expected:
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(
                    error.getvalue(),
                    "This permission predates the restore. Revoke the saved permission before reviewing it again.\n",
                )
            else:
                self.assertEqual(error.getvalue(), "")
            return output.getvalue()

        self.assertIn("already_granted: no", run("grant"))
        original = self.changes()
        self.assertEqual(len(original), 1)
        self.assertIn("already_granted: yes", run("grant"))
        self.assertEqual(self.changes(), original)
        self.capture()
        restored = self.apply(self.prepare())
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.assertLess(original[-1][2], restored.admission.transition_sequence)
        run("grant", expected=1)
        self.assertEqual(self.changes(), original)
        self.assertIn("grant_found: yes", run("revoke"))
        self.assertIn("already_revoked: yes", run("revoke"))
        self.assertIn("reactivated: yes", run("grant"))
        self.assertIn("already_granted: yes", run("grant"))
        events = self.changes()
        self.assertEqual(events[:-2], original)
        self.assertEqual(
            [event[1] for event in events[-2:]],
            [SCOPED_PERMISSION_REVOKED_EVENT_TYPE, SCOPED_PERMISSION_GRANTED_EVENT_TYPE],
        )
        self.assertGreater(events[-2][2], restored.admission.transition_sequence)

    def test_agent_run(self):
        _, _, args = ConnectionAuthorityContract.prepare_agent_authority(self)
        self.check_cli("agent-runs", **args)

    def test_model_inference(self):
        _, _, args = ConnectionAuthorityContract.prepare_agent_authority(self)
        self.check_cli(
            "model-inference",
            plugin_source_roots=args["plugin_source_roots"],
            caller_plugin_id=lifecycle.AGENT_PLUGIN_ID,
            provider_id=lifecycle.MODEL_PROVIDER_ID,
            model_id=lifecycle.MODEL_ID,
        )

    def test_indexing_cannot_reconfirm_an_embedding_grant_from_before_restore(self):
        from unittest.mock import patch

        from branespace.app.services.relevance.query.authorization import (
            RelevanceAuthorizationCeremonyConflict,
        )
        from branespace.app.services.relevance.runtime.embedding_authority import (
            require_embedding_grant,
        )
        from tests.integration.relevance.maintenance import test_authorization_ceremony as fixture

        owner, _, args = ConnectionAuthorityContract.prepare_embedding_authority(self)
        owner.grant_model_embedding_authority(**args)
        original = self.changes()
        self.capture()
        self.apply(self.prepare())
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        args["storage_provider"] = self.provider
        model = owner.derive_model_embedding_authority(
            **{key: value for key, value in args.items() if key != "command_origin"}
        )
        scope = fixture._scope()
        with patch.object(fixture, "sqlite_storage_provider", return_value=self.provider):
            ceremony = fixture._ceremony(self.home, scope)
        prepared = ceremony._planner.prepare_authorization_route.return_value

        def prepare(**_):
            require_embedding_grant(
                storage=ceremony._storage,
                caller_plugin_id=model.caller_plugin_id,
                authority_scope=model.scope,
                binding_digest=scope.embedding_binding_digest,
            )
            return prepared

        ceremony._planner.prepare_authorization_route.side_effect = prepare
        request = dict(
            source_plugin_id=scope.source_plugin_id,
            authority_scope_digest=model.scope.digest,
            embedding_binding_digest=scope.embedding_binding_digest,
            authorize_exact_scope=True,
        )
        with self.assertRaises(RelevanceAuthorizationCeremonyConflict):
            ceremony.grant_embedding(**request)
        self.assertEqual(self.changes(), original)
        self.assertIsNotNone(ceremony.inspect().routes[0].embedding_permission)
        self.assertTrue(owner.revoke_model_embedding_authority(**args).grant_found)
        route = ceremony.grant_embedding(**request).routes[0]
        self.assertIsNone(route.embedding_permission)
        self.assertIs(route.state, fixture.RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED)
        self.assertEqual(
            [kind for _, kind, _ in self.changes()[len(original) :]],
            [SCOPED_PERMISSION_REVOKED_EVENT_TYPE, SCOPED_PERMISSION_GRANTED_EVENT_TYPE],
        )

    def test_model_embedding(self):
        _, _, args = ConnectionAuthorityContract.prepare_embedding_authority(self)
        self.check_cli("model-embedding", **args)
