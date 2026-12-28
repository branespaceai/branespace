"""Real activated source/registration/selection joins before any discovery effect."""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from uuid import uuid4

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
    resolve_oauth_discovery_source,
)
from branespace.data_layer.common.authorization_journal.source.inputs import CurrentSourceInputs
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import ConnectionStatus
from tests.integration.extensions.authorization.registration import (
    test_source_setup as setup_fixture,
)
from tests.support.substrate.home import sqlite_session


class OAuthDiscoverySourceTests(unittest.TestCase):
    def supplied_inputs(self):
        source, registration, selection, *_ = self.selected()
        discovery = discover_source_plugins(self.roots)
        borrowed = discovery, discover_activation_manifest_candidates(discovery)
        with closing(connect_existing_database(database_path(self.home))) as database:
            session = sqlite_session(database, SQLiteUnitOfWork(database))
            with session.read_snapshot():
                connection, revision = session.connections.get_active_with_event_revision(
                    source.connection_id
                )
                activation = session.lifecycle.current_activation_facts()
                history = session.history.current()
                expected = inspect_oauth_discovery_source(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    runtime=self.runtime,
                    source_id=source.source_brane_id,
                    revision=source.revision,
                    callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                    storage_session=session,
                    _source_inputs=borrowed,
                )

        class PureParticipant:
            def require_observed_history(_, expected_history):
                self.assertEqual(expected_history, history)

            def __getattr__(_, name):
                raise AssertionError("pure source join accessed storage: " + name)

        inputs = CurrentSourceInputs(source, connection, revision, registration, selection)
        return expected, {
            "home": self.home,
            "plugin_source_roots": self.roots,
            "runtime": self.runtime,
            "source_id": source.source_brane_id,
            "revision": source.revision,
            "callback_uri": "http://127.0.0.1:8765/api/v1/oauth/callback",
            "storage_session": PureParticipant(),
            "_source_inputs": borrowed,
            "_current_inputs": inputs,
            "_activation_facts": activation,
        }

    def test_supplied_current_source_connection_and_choice_changes_are_rejected(self):
        _, args = self.supplied_inputs()
        current = args["_current_inputs"]
        for altered in (
            replace(current, source=replace(current.source, revision=current.source.revision + 1)),
            replace(current, source=replace(current.source, source_brane_id=str(uuid4()))),
            replace(current, source=replace(current.source, state="disabled")),
            replace(current, connection_revision=current.connection_revision + 1),
            replace(current, connection_revision=True),
            replace(
                current,
                connection=replace(
                    current.connection,
                    status=ConnectionStatus.DISABLED,
                    disabled_at=current.connection.updated_at,
                ),
            ),
            replace(current, registration=None),
            replace(current, selection=None),
        ):
            with self.subTest(inputs=altered), self.assertRaises(OAuthDiscoverySourceUnavailable):
                inspect_oauth_discovery_source(**(args | {"_current_inputs": altered}))

    @classmethod
    def setUpClass(cls):
        setup_fixture.OAuthSourceSetupTests.setUpClass.__func__(cls)

    setUp = setup_fixture.OAuthSourceSetupTests.setUp
    disable_steward = setup_fixture.OAuthSourceSetupTests.disable_steward
    commands_for = setup_fixture.OAuthSourceSetupTests.commands_for
    new_connection = setup_fixture.OAuthSourceSetupTests.new_connection
    registration_command = setup_fixture.OAuthSourceSetupTests.registration_command
    selection_setup = setup_fixture.OAuthSourceSetupTests.selection_setup
    review_patch = staticmethod(setup_fixture.OAuthSourceSetupTests.review_patch)
    selection_patch = staticmethod(setup_fixture.OAuthSourceSetupTests.selection_patch)

    def selected(self):
        commands, source, registration, register, args = self.selection_setup()
        with self.selection_patch(
            side_effect=lambda *, snapshot: snapshot["options"][0]["option_id"]
        ):
            selection = commands.select_from_controlling_terminal(
                source_id=source.source_brane_id, expected_source_revision=source.revision
            )
        return source, registration, selection, commands, register, args

    def resolve(self, source, *, runtime=None, revision=None, callback=None):
        def joined():
            with closing(connect_existing_database(database_path(self.home))) as db:
                transactions = SQLiteUnitOfWork(db)
                with transactions.transaction() as scope:
                    return resolve_oauth_discovery_source(
                        scope=scope,
                        home=self.home,
                        plugin_source_roots=self.roots,
                        runtime=self.runtime if runtime is None else runtime,
                        source_id=source.source_brane_id,
                        revision=source.revision if revision is None else revision,
                        callback_uri=callback or "http://127.0.0.1:8765/api/v1/oauth/callback",
                        storage_session=sqlite_session(db, transactions),
                    )

        with self.commands._mounted.open_operation_scope() as runtime_scope:
            return runtime_scope._run_while_active(joined)
