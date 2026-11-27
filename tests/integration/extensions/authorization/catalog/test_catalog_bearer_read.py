"""Each bearer callback joins canonical authority through a fresh selected reader."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.governance.connections.catalog import credentials
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.governance.authorizations import ceremonies
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool

from . import test_oauth_mcp as fixture
from .selected_readers import bearer_readers


class CatalogBearerConjunctiveReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compose the existing fixture without inheriting its unrelated test suite.
        cls.addClassCleanup(fixture.OAuthMcpCatalogTests.doClassCleanups)
        fixture.OAuthMcpCatalogTests.setUpClass()

    def setUp(self):
        self.f = fixture.OAuthMcpCatalogTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.authority = self.f.setup_catalog()

    @contextmanager
    def readers(self):
        original = connect_readonly_database
        connections = []

        def connect(*args, **kwargs):
            database = original(*args, **kwargs)
            connections.append(database)
            return database

        with bearer_readers(self.f.catalog, connect):
            yield connections

    def assert_readers_closed(self, connections):
        self.assertTrue(connections)
        self.assertTrue(all(self.reader_closed(database) for database in connections))

    @staticmethod
    def reader_closed(database):
        try:
            # This property also works from the fixture HTTP thread; a
            # cross-thread execute error must not masquerade as closure.
            _ = database.in_transaction
        except sqlite3.ProgrammingError:
            return True
        return False

    def revoke_catalog_grant(self):
        revoked = catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.f.review.authority_requirement_id,
        )
        self.assertNotEqual(revoked.grant_revision, self.f.review.grant_revision)
        self.assertEqual(revoked.grant_status, "revoked")

    def test_each_bearer_callback_joins_authorization_once_on_a_fresh_reader(self):
        original_guard = credentials.require_catalog_bearer_current
        original_read = ceremonies.SQLiteAuthorizationCeremonyStore.get_for_binding_digest
        callback_joins = []
        callback_connections = []
        callback_sessions = []
        active_joins = None
        active_sessions = None
        provider_type = type(self.authority._provider)
        original_session = provider_type.session
        original_phase = provider_type.phase_session

        @contextmanager
        def session(provider, **kwargs):
            if active_sessions is not None:
                active_sessions.append(kwargs.get("readonly", False))
            with original_session(provider, **kwargs) as storage:
                yield storage

        @contextmanager
        def phase(provider, **kwargs):
            if active_sessions is not None:
                active_sessions.append(kwargs.get("readonly", False))
            with original_phase(provider, **kwargs) as owner:
                yield owner

        def join(store, *args, **kwargs):
            if active_joins is not None:
                active_joins.append(args[0])
            return original_read(store, *args, **kwargs)

        def guard(context):
            nonlocal active_joins, active_sessions
            self.assertIsNone(active_joins)
            active_joins = []
            active_sessions = []
            start = len(connections)
            try:
                return original_guard(context)
            finally:
                callback_joins.append(tuple(active_joins))
                callback_connections.append(tuple(connections[start:]))
                callback_sessions.append(tuple(active_sessions))
                active_joins = None
                active_sessions = None
                self.assert_readers_closed(connections)

        original_vault_read = self.f.vault.read_secret

        def read_vault(*args, **kwargs):
            self.assert_readers_closed(connections)
            return original_vault_read(*args, **kwargs)

        def respond(body, _headers):
            self.assert_readers_closed(connections)
            return reply(body, {"tools": [tool("current_catalog")]})

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(
                ceremonies.SQLiteAuthorizationCeremonyStore, "get_for_binding_digest", join
            ),
            patch.object(self.f.vault, "read_secret", read_vault),
            patch.object(provider_type, "session", session),
            patch.object(provider_type, "phase_session", phase),
            fault_server(self.f.http, respond) as requests,
        ):
            result = self.f.discover()

        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(requests), 1)
        # Custody creation; release pre/post; vault read pre/post; raw response
        # pre/post; normalized response pre/post. The former extra read at
        # _read_bearer entry duplicated the vault's immediately following fence.
        self.assertEqual(len(callback_joins), 9)
        self.assertEqual([len(items) for items in callback_joins], [1] * len(callback_joins))
        self.assertEqual(len({items[0] for items in callback_joins}), 1)
        self.assertEqual([len(items) for items in callback_connections], [1] * 9)
        self.assertEqual(len({id(items[0]) for items in callback_connections}), 9)
        self.assertEqual(callback_sessions, [(True,)] * 9)
        self.assert_readers_closed(connections)
        self.f.check_use()

    def test_real_catalog_callbacks_borrow_provenance_but_keep_fresh_authority(self):
        from branespace.app.services.governance.authorizations.lifecycle import readiness
        from branespace.app.services.governance.connections.catalog.context import _CatalogContext
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition import reuse
        from branespace.data_layer.common.authorization_journal.phase import activation

        dispatch = readiness._resolve_catalog_dispatch_snapshot.__code__
        canonical = reuse.read_prompt_current.__code__
        callbacks, acquisitions, owners, lifecycle_reads = [], [], [], []
        boundaries = {
            getattr(_CatalogContext, name).__code__: name
            for name in ("require_oauth_access_token", "admit_bearer_response", "_admit_normalized")
        }

        def observe(frame, event, _result):
            context = self.f.catalog._live
            if context is None or not context._open:
                return
            if frame.f_code is dispatch and event == "call":
                owner = context._observations
                caller = frame.f_back
                while caller is not None and caller.f_code not in boundaries:
                    caller = caller.f_back
                callbacks.append(
                    (
                        None if caller is None else boundaries[caller.f_code],
                        getattr(frame.f_locals["storage"], "_prompt_observations", None) is owner,
                    )
                )
                if not owners or owners[-1] is not owner:
                    owners.append(owner)
            elif frame.f_code is canonical and event == "return" and _result is not None:
                acquisitions.append((context._observations, frame.f_locals["loaded"]))
            elif (
                frame.f_code is activation.decode_records.__code__
                and event == "return"
                and _result is not None
                and not frame.f_locals["require_all"]
            ):
                lifecycle_reads.append((len(_result), len(frame.f_locals["plugin_ids"])))

        prior = sys.getprofile()
        try:
            sys.setprofile(observe)
            with fault_server(
                self.f.http, lambda body, _: reply(body, {"tools": [tool("proven")]})
            ) as requests:
                result = self.f.discover()
        finally:
            sys.setprofile(prior)

        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(requests), 1)
        # The original response scanners examine private bytes locally. Each
        # response still has a fresh authority check before its result leaves.
        self.assertEqual(
            callbacks,
            [
                (name, True)
                for name in (
                    "require_oauth_access_token",
                    "require_oauth_access_token",
                    "admit_bearer_response",
                    "_admit_normalized",
                )
            ],
        )
        self.assertEqual(len(owners), 1)
        self.assertTrue(owners[0]._closed)
        self.assertTrue(
            any(0 < installed < declared for installed, declared in lifecycle_reads),
            "The normal catalog did not consume installed lifecycle rows from its source read.",
        )
        self.assertTrue(
            any(owner is owners[0] and not loaded for owner, loaded in acquisitions),
            "The composed callback never reused a proven canonical closure.",
        )
        self.f.check_use()

    def test_grant_revoked_after_last_materialization_is_denied_before_vault_access(self):
        original_guard = credentials.require_catalog_bearer_current
        original_prepare = self.authority._prepare_catalog_participants
        inside_callback = False
        changed = False
        revoked = False
        succeeded = []
        rejected = []
        closed_at_return = []

        def prepare(*args, **kwargs):
            nonlocal changed, revoked
            participants = original_prepare(*args, **kwargs)
            if inside_callback and not changed:
                changed = True
                # Commit through the real grant writer after the final
                # materialization returns, before the new snapshot begins.
                self.revoke_catalog_grant()
                revoked = True
            return participants

        def guard(context):
            nonlocal inside_callback
            inside_callback = True
            try:
                result = original_guard(context)
            except Exception:
                rejected.append(context)
                raise
            else:
                succeeded.append(context)
                return result
            finally:
                inside_callback = False
                closed_at_return.append(tuple(self.reader_closed(db) for db in connections))

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(self.authority, "_prepare_catalog_participants", prepare),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Revoked grant reached vault"),
            ) as vault,
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
        ):
            result = self.f.discover()

        self.assertTrue(changed)
        self.assertTrue(revoked)
        self.assertEqual(succeeded, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(len(closed_at_return), 1)
        self.assertTrue(closed_at_return[0])
        self.assertTrue(all(closed_at_return[0]))
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()
        self.assert_readers_closed(connections)

    def test_revocation_between_callbacks_is_read_fresh_on_the_same_context(self):
        original_guard = credentials.require_catalog_bearer_current
        succeeded = []
        rejected = []
        closed_at_return = []

        def guard(context):
            try:
                result = original_guard(context)
            except Exception:
                rejected.append(context)
                raise
            finally:
                closed_at_return.append(tuple(self.reader_closed(db) for db in connections))
            succeeded.append(context)
            if len(succeeded) == 1:
                self.revoke_catalog_grant()
            return result

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(
                self.f.vault, "read_secret", side_effect=AssertionError("Stale grant reached vault")
            ) as vault,
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
        ):
            result = self.f.discover()

        self.assertEqual(len(succeeded), 1)
        self.assertEqual(len(rejected), 1)
        self.assertIs(succeeded[0], rejected[0])
        self.assertEqual(len(closed_at_return), 2)
        self.assertTrue(all(items and all(items) for items in closed_at_return))
        self.assertGreaterEqual(len(connections), 2)
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()
        self.assert_readers_closed(connections)

    def _change_between_proven_callbacks(self, *, foreign):
        from branespace.app.services.governance.connections import disable_connection
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition import reuse

        guard = credentials.require_catalog_bearer_current
        native_code = reuse.read_prompt_current.__code__
        observed, passed, rejected = [], [], []
        provider = self.authority._provider

        def trace(frame, event, _value):
            if frame.f_code is native_code and event == "call":
                observed.append(frame.f_locals["observations"])

        def guarded(context):
            try:
                result = guard(context)
            except Exception:
                rejected.append(context)
                raise
            passed.append(context)
            self.assertIn(context._observations, observed)
            self.assertEqual(provider.connection_owner.state().active, 0)
            generation = provider.local_changes.prompt_generation
            if foreign:
                script = """
import sys
from pathlib import Path
from branespace.app.services.governance.connections import disable_connection
from tests.support.substrate.home import sqlite_storage_provider
home = Path(sys.argv[1])
disable_connection(home=home, connection_id=sys.argv[2], command_origin="local.cli",
                   storage_provider=sqlite_storage_provider(home))
"""
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.f.home),
                        self.f.connection.connection_id,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(provider.local_changes.prompt_generation, generation)
            else:
                disable_connection(
                    home=self.f.home,
                    connection_id=self.f.connection.connection_id,
                    command_origin="local.cli",
                    storage_provider=provider,
                )
                self.assertGreater(provider.local_changes.prompt_generation, generation)
            return result

        previous = sys.getprofile()
        try:
            sys.setprofile(trace)
            with (
                patch.object(credentials, "require_catalog_bearer_current", guarded),
                patch.object(
                    self.f.vault,
                    "read_secret",
                    side_effect=AssertionError("Stale source reached vault"),
                ) as vault,
                fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
            ):
                result = self.f.discover()
        finally:
            sys.setprofile(previous)
        self.assertEqual(len(passed), 1)
        self.assertEqual(rejected, passed)
        self.assertTrue(passed[0]._observations._closed)
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()

    def test_proven_callback_rechecks_local_source_change_before_credential_release(self):
        self._change_between_proven_callbacks(foreign=False)

    def test_proven_callback_rechecks_foreign_source_change_before_credential_release(self):
        self._change_between_proven_callbacks(foreign=True)
