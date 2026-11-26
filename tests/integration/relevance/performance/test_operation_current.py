"""Actual SQLite acquisition costs and exact authority dependency fences."""

import unittest
from contextlib import contextmanager
from dataclasses import asdict, replace
from functools import wraps
from unittest.mock import patch

from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.data_layer.relevance.current.phase import (
    CurrentOperationReader,
    projection_operation_session,
)
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
)
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.transactions.connections import ConnectionOwner
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
    ProjectionOperationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.maintenance import test_generation_currentness as fixture
from tests.integration.relevance.maintenance._fixtures import metadata

from .meter import SQLiteMeter


class SQLiteProjectionCurrentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.HostProjectionRecoveryCurrentnessTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        # A canonical scoped grant is sufficient for the storage-facts test;
        # authorization decisions remain with the maintenance semantic owner.
        self.payload = {"schema_version": 1, "fixture": "closed-operation-facts"}
        self.grant = relevance_host_projection_maintenance_grant(
            authority_scope_digest=scoped_authority_scope_digest(self.payload),
        )
        with patch.object(
            fixture,
            "metadata",
            side_effect=lambda generation: metadata(
                generation,
                maintenance_authority_scope_digest=self.grant.authority_scope_digest,
            ),
        ):
            self.record = self.fixture._open_unresolved_operation()
        self.storage = self.fixture.storage
        self.request = ProjectionOperationCurrentRequest(self.record, "execute", self.grant)
        self._permission("grant")

    def _permission(self, operation):
        with self.storage.provider.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            return getattr(service, operation + "_in_current_transaction")(
                **asdict(self.grant),
                scope=scope,
                actor_id="fixture",
                **({"authority_scope": self.payload} if operation == "grant" else {}),
            )

    def _transition(self, session, scope, state):
        record = self.record
        # Settle the fixture's synthetic failed dispatch before cancellation;
        # native guards correctly forbid terminalizing an in-flight Job alone.
        session.relevance_projections.invalidate_after_terminal_provider_outcome(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=record.lifecycle_state,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            expected_inflight_operation=record.inflight_operation,
            terminal_provider_outcome="not_committed",
            terminal_provider_outcome_digest="sha256:" + "b" * 64,
            now="2026-10-30T12:00:00.000Z",
        )
        RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session.transactions
        ).transition_job_in_current_transaction(
            scope=scope,
            job_id=self.record.job_id,
            state=state,
            actor_id="fixture",
        )

    def test_fresh_grant_lookup_does_not_walk_other_grants(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

        def measured():
            with self.storage.provider.session(readonly=True) as session, session.read_snapshot():
                steps = []
                connection = native_sqlite_connection(session._connection)
                connection.set_progress_handler(lambda: steps.append(1) or 0, 10)
                try:
                    record, revision = session.scoped_permissions.get_current_with_event_revision(
                        **asdict(self.grant)
                    )
                finally:
                    connection.set_progress_handler(None, 0)
                self.assertEqual(record.to_grant(), self.grant)
                self.assertGreater(revision, 0)
                return 10 * len(steps)

        before = measured()
        with self.storage.provider.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            for index in range(300):
                payload = dict(self.payload, unrelated=index)
                service.grant_in_current_transaction(
                    **asdict(
                        replace(
                            self.grant,
                            authority_scope_digest=scoped_authority_scope_digest(payload),
                        )
                    ),
                    authority_scope=payload,
                    scope=scope,
                    actor_id="fixture",
                )
        self.assertLessEqual(measured(), before * 1.10 + 100)

    def test_exact_bundle_parity_and_unchanged_read_requires_two_native_acquisitions(self):
        meter = SQLiteMeter()
        with (
            meter.enabled(),
            meter.measure("read"),
            self.storage.read_operation(self.request) as selected,
        ):
            current = selected.current_operation
            facts = current.read()
            self.assertEqual(facts.durable, self.record)
            self.assertEqual(facts.job.id, self.record.job_id)
            self.assertEqual(facts.grant.to_grant(), self.grant)
            self.assertIsInstance(facts.grant_revision, int)
            self.assertFalse(selected.read_completed_unchanged())
            self.assertIs(current.read(), facts)
        self.assertTrue(selected.read_completed_unchanged())
        with self.assertRaises(TransactionScopeError):
            current.read()
        report = meter.report()
        self.assertTrue(report["valid"])
        statements = report["windows"][0]["statements"]
        self.assertEqual(statements.get("SELECT", 0) + statements.get("WITH", 0), 2)
        with self.storage.read() as ordinary:
            self.assertEqual(facts.identity, ordinary.source.session.local_identity.read())
            self.assertEqual(facts.job, ordinary.runtime.get_job(self.record.job_id))
            self.assertEqual(
                (facts.grant, facts.grant_revision),
                ordinary.grants.get_current_with_event_revision(**asdict(self.grant)),
            )

    def test_native_writer_change_requires_third_bundle_and_preserves_commit(self):
        meter = SQLiteMeter()
        with (
            meter.enabled(),
            meter.measure("write"),
            self.storage.provider.projection_operation_session(
                self.request,
                expected_history=self.storage.history,
            ) as (session, scope, current),
        ):
            journal = ProjectionOperationRecord(
                self.record.job_id,
                self.record.inflight_operation,
                "sha256:" + "a" * 64,
                None,
                ProjectionOperationState.RESERVED,
                False,
                0,
                None,
            )
            session.relevance_journal.save(record=journal, previous=None, scope=scope)
            current.refresh()
        report = meter.report()
        self.assertTrue(report["valid"])
        sites = report["windows"][0]["read_sites"]
        self.assertEqual(
            sum(
                count
                for site, count in sites.items()
                if "transactions/fact_readers.py:read:" in site
            ),
            3,
        )
        with self.storage.read() as selected:
            self.assertEqual(
                selected.source.session.relevance_journal.get(
                    job_id=self.record.job_id,
                    operation_id=self.record.inflight_operation.operation_id,
                ),
                journal,
            )

    def test_independent_confirmation_rejects_committed_job_change(self):
        observe = SQLiteProfilePreparationChangeReader.observe_phase
        changed = []

        def confirm(reader, acquire, *, cursor=None):
            with self.storage.provider.session() as session, session.transaction() as scope:
                self._transition(session, scope, JobState.CANCELLED)
            changed.append(True)
            return observe(reader, acquire, cursor=cursor)

        with (
            patch.object(SQLiteProfilePreparationChangeReader, "observe_phase", confirm),
            self.assertRaises(CoreStorageUnavailable),
            self.storage.read_operation(self.request) as selected,
        ):
            self.assertEqual(selected.current_operation.read().job.state, JobState.RUNNING)
        self.assertEqual(changed, [True])
        self.assertFalse(selected.read_completed_unchanged())

    def test_revoke_regrant_cannot_preserve_the_confirmed_dependency(self):
        observe = SQLiteProfilePreparationChangeReader.observe_phase
        changed = []

        def confirm(reader, acquire, *, cursor=None):
            self._permission("revoke")
            self._permission("grant")
            # Equal timestamps must not conceal a real revoke/regrant occurrence.
            with self.storage.provider.session() as session, session.transaction():
                session._connection.execute(
                    "UPDATE scoped_permission_grants SET granted_at=? "
                    "WHERE authority_scope_digest=?",
                    (before.grant.granted_at, self.grant.authority_scope_digest),
                )
            changed.append(True)
            return observe(reader, acquire, cursor=cursor)

        with (
            patch.object(SQLiteProfilePreparationChangeReader, "observe_phase", confirm),
            self.assertRaises(CoreStorageUnavailable),
            self.storage.read_operation(self.request) as selected,
        ):
            before = selected.current_operation.read()
        self.assertEqual(changed, [True])
        self.assertFalse(selected.read_completed_unchanged())
        with self.storage.read_operation(self.request) as after:
            current = after.current_operation.read()
            self.assertEqual(current.grant.to_grant(), before.grant.to_grant())
            self.assertEqual(current.grant, before.grant)
            self.assertGreater(current.grant_revision, before.grant_revision)

    def test_unrelated_committed_prefix_does_not_claim_an_unchanged_read(self):
        observe = SQLiteProfilePreparationChangeReader.observe_phase

        def confirm(reader, acquire, *, cursor=None):
            with self.storage.provider.session() as session, session.transaction():
                session.events.append(
                    event_type="fixture.current.unrelated",
                    source="fixture",
                    actor_id=None,
                    payload={"schema_version": 1},
                )
            return observe(reader, acquire, cursor=cursor)

        with (
            patch.object(SQLiteProfilePreparationChangeReader, "observe_phase", confirm),
            self.storage.read_operation(self.request) as selected,
        ):
            self.assertEqual(selected.current_operation.read().durable, self.record)
        self.assertFalse(selected.read_completed_unchanged())

    def test_changed_writer_dependency_rolls_back(self):
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.storage.provider.projection_operation_session(
                self.request,
                expected_history=self.storage.history,
            ) as (session, scope, current),
        ):
            self._transition(session, scope, JobState.CANCELLED)
            self.assertEqual(current.refresh().job.state, JobState.CANCELLED)
        with self.storage.read_operation(self.request) as selected:
            self.assertEqual(selected.current_operation.read().job.state, JobState.RUNNING)

    def test_cleanup_failure_withholds_completion(self):
        owner = SQLiteConnectionOwner(self.storage.provider.path)
        provider = replace(self.storage.provider, connection_owner=owner)
        selected_storage = RelevanceProjectionStorage(self.fixture.home, storage_provider=provider)
        try:
            with (
                patch.object(SQLiteUnitOfWork, "retire", side_effect=RuntimeError("cleanup")),
                self.assertRaises(ConversationStorageError),
                selected_storage.read_operation(self.request) as selected,
            ):
                current = selected.current_operation
                self.assertFalse(current.unchanged())
            self.assertFalse(current.unchanged())
            self.assertFalse(selected.read_completed_unchanged())
        finally:
            with self.assertRaises(CoreStorageUnavailable):
                owner.close()

    def _use_selected_retention(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        selected = self.enterContext(select_core_storage(self.fixture.home))
        provider = selected.conversation_storage()
        self.assertIsNotNone(provider.expected_revision)
        self.storage = RelevanceProjectionStorage(self.fixture.home, storage_provider=provider)

    def test_warm_closed_and_ordinary_reads_skip_identity_and_grant_payloads(self):
        self._use_selected_retention()
        from branespace.data_layer.sqlite.governance.permissions import scoped_store
        from branespace.data_layer.sqlite.relevance.projections import operation_current
        from branespace.data_layer.transactions.fact_readers import FactComponents

        with self.storage.read_operation(self.request) as selected:
            expected = selected.current_operation.read()
        read = FactComponents.read
        payload_roles = []

        def observe(components, connection, sql, parameters):
            rows = read(components, connection, sql, parameters)
            payload_roles.extend(
                row["record_role"]
                for row in rows
                if row["record_role"].startswith("identity_")
                or row["record_role"] == "operation_grant"
            )
            return rows

        with (
            patch.object(
                self.storage.provider.connection_owner.fact_retention._components[1],
                "identity_decode",
                side_effect=AssertionError("warm identity decoded"),
            ),
            patch.object(
                scoped_store,
                "decode_current_grant_records",
                side_effect=AssertionError("warm grant decoded"),
            ),
            patch.object(
                operation_current,
                "decode_current_grant_records",
                side_effect=AssertionError("warm operation grant decoded"),
            ),
            patch.object(
                FactComponents,
                "__init__",
                side_effect=AssertionError("installed manifest recompiled"),
            ),
            patch.object(FactComponents, "read", observe),
        ):
            with self.storage.read_operation(self.request) as selected:
                self.assertEqual(selected.current_operation.read(), expected)
            with self.storage.read() as selected:
                self.assertEqual(selected.source.session.local_identity.read(), expected.identity)
                self.assertEqual(
                    selected.grants.get_current_with_event_revision(**asdict(self.grant)),
                    (expected.grant, expected.grant_revision),
                )
        self.assertEqual(payload_roles, [])

    def test_unrelated_exact_grant_does_not_rebuild_retained_grant(self):
        self._use_selected_retention()
        from branespace.data_layer.sqlite.governance.permissions import scoped_store
        from branespace.data_layer.sqlite.relevance.projections import operation_current

        with self.storage.read_operation(self.request):
            pass
        grant, payload = self.grant, self.payload
        try:
            self.payload = {"schema_version": 1, "fixture": "another-exact-key"}
            self.grant = replace(
                grant, authority_scope_digest=scoped_authority_scope_digest(self.payload)
            )
            self._permission("grant")
        finally:
            self.grant, self.payload = grant, payload
        with (
            patch.object(
                self.storage.provider.connection_owner.fact_retention._components[1],
                "identity_decode",
                side_effect=AssertionError("unrelated identity rebuilt"),
            ),
            patch.object(
                scoped_store,
                "decode_current_grant_records",
                side_effect=AssertionError("unrelated grant rebuilt"),
            ),
            patch.object(
                operation_current,
                "decode_current_grant_records",
                side_effect=AssertionError("unrelated operation grant rebuilt"),
            ),
            self.storage.read_operation(self.request) as selected,
        ):
            self.assertEqual(selected.current_operation.read().grant.to_grant(), self.grant)

    def test_direct_second_process_projection_write_invalidates_payload(self):
        self._use_selected_retention()
        import subprocess
        import sys

        from branespace.data_layer.sqlite.relevance.projections import (
            operation_current as scoped_store,
        )

        with self.storage.read_operation(self.request):
            pass
        script = (
            "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
            "c.execute('UPDATE scoped_permission_grants SET granted_at=granted_at "
            "WHERE authority_scope_digest=?',(sys.argv[2],)); c.commit(); c.close()"
        )
        subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.storage.provider.path),
                self.grant.authority_scope_digest,
            ],
            check=True,
            capture_output=True,
        )
        with patch.object(
            scoped_store,
            "decode_current_grant_records",
            wraps=scoped_store.decode_current_grant_records,
        ) as decode:
            with self.storage.read_operation(self.request) as selected:
                self.assertEqual(selected.current_operation.read().grant.to_grant(), self.grant)
            self.assertGreater(decode.call_count, 0)

    def test_rolled_back_projection_write_cannot_publish_writer_facts(self):
        self._use_selected_retention()
        from branespace.data_layer.sqlite.governance.permissions import scoped_store

        with self.storage.read_operation(self.request):
            pass
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.storage.provider.session() as session,
            session.transaction(),
        ):
            session._connection.execute(
                "UPDATE scoped_permission_grants SET granted_at=granted_at WHERE authority_scope_digest=?",
                (self.grant.authority_scope_digest,),
            )
            session.scoped_permissions.get_current_with_event_revision(**asdict(self.grant))
            raise RuntimeError("rollback")
        with (
            patch.object(
                scoped_store,
                "decode_current_grant_records",
                side_effect=AssertionError("rolled-back fact published"),
            ),
            self.storage.read_operation(self.request) as selected,
        ):
            self.assertEqual(selected.current_operation.read().grant.to_grant(), self.grant)

    def test_failed_read_cleanup_publishes_no_candidates(self):
        self._use_selected_retention()
        owner = SQLiteConnectionOwner(self.storage.provider.path)
        provider = replace(self.storage.provider, connection_owner=owner)
        try:
            with (
                patch.object(SQLiteUnitOfWork, "retire", side_effect=RuntimeError("cleanup")),
                self.assertRaises(ConversationStorageError),
                provider.session(readonly=True) as session,
                session.read_snapshot(),
            ):
                session.local_identity.read()
                session.scoped_permissions.get_current_with_event_revision(**asdict(self.grant))
            self.assertEqual(len(owner.fact_retention._entries), 0)
        finally:
            with self.assertRaises(CoreStorageUnavailable):
                owner.close()

    def test_selected_revoked_fact_and_recovery_are_cold_and_warm_equivalent(self):
        self._use_selected_retention()
        self._permission("revoke")
        with self.storage.read_operation(self.request) as selected:
            expected = selected.current_operation.read()
            self.assertEqual(expected.grant.status.value, "revoked")
        with self.storage.read_operation(self.request) as selected:
            self.assertEqual(selected.current_operation.read(), expected)
        recovery = ProjectionOperationCurrentRequest(self.record, "recover_receipt")
        for _ in range(2):
            with self.storage.read_operation(recovery) as selected:
                self.assertIsNone(selected.current_operation.read().grant)

    def test_missing_heads_and_ambiguous_selector_events_fail_closed(self):
        self._use_selected_retention()
        import json
        import sqlite3
        from contextlib import closing
        from uuid import uuid4

        with self.storage.read_operation(self.request):
            pass
        with closing(sqlite3.connect(self.storage.provider.path, isolation_level=None)) as database:
            before = database.execute("SELECT revision FROM scoped_grant_invalid_state").fetchone()[
                0
            ]
            fields = dict(
                asdict(self.grant), risk_class=self.grant.risk_class.value, caller_plugin_id="other"
            )
            payload = json.dumps(fields)
            payload = payload[:-1] + ',"caller_plugin_id":"ambiguous"}'
            database.execute(
                "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
                (str(uuid4()), "kernel.permission.scoped_granted", "test", payload),
            )
            self.assertEqual(
                database.execute("SELECT revision FROM scoped_grant_invalid_state").fetchone()[0],
                before + 1,
            )
            database.execute("BEGIN")
            database.execute("DELETE FROM scoped_grant_invalid_state")
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("UPDATE scoped_permission_grants SET granted_at=granted_at")
            database.execute("ROLLBACK")
            database.execute(
                "DELETE FROM scoped_grant_fact_state WHERE authority_scope_digest=?",
                (self.grant.authority_scope_digest,),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute(
                    "UPDATE scoped_permission_grants SET granted_at=granted_at "
                    "WHERE authority_scope_digest=?",
                    (self.grant.authority_scope_digest,),
                )
        with (
            self.assertRaises((ValueError, ConversationStorageError)),
            self.storage.read_operation(self.request),
        ):
            pass

    def test_phantom_private_owner_and_delete_cascade_advance_exact_identity_head(self):
        self._use_selected_retention()
        import sqlite3
        from contextlib import closing
        from uuid import uuid4

        with self.storage.read_operation(self.request) as selected:
            identity = selected.current_operation.read().identity
        self.assertIsNotNone(identity)
        with closing(sqlite3.connect(self.storage.provider.path, isolation_level=None)) as database:
            database.execute("PRAGMA foreign_keys=ON")

            def head():
                return database.execute(
                    "SELECT revision FROM local_identity_fact_state"
                ).fetchone()[0]

            before = head()
            ordinary, phantom = str(uuid4()), str(uuid4())
            database.execute(
                "INSERT INTO relations(id,relation_type,source_event_id) "
                "SELECT ?,'kernel.identity.owns_resource.v1',source_event_id FROM relations WHERE id=?",
                (ordinary, identity.ownership_relation_id),
            )
            database.execute(
                "INSERT INTO relation_participants VALUES(?,3,'space','brane',?)",
                (ordinary, identity.private_space_id),
            )
            self.assertEqual(head(), before)
            database.execute(
                "INSERT INTO relations(id,relation_type,source_event_id) "
                "SELECT ?,relation_type,source_event_id FROM relations WHERE id=?",
                (phantom, identity.ownership_relation_id),
            )
            database.execute(
                "INSERT INTO relation_participants VALUES(?,2,'space','brane',?)",
                (phantom, identity.private_space_id),
            )
            duplicate = head()
            self.assertGreater(duplicate, before)
            with self.assertRaises(ValueError), self.storage.read_operation(self.request):
                pass
            database.execute("DELETE FROM relations WHERE id=?", (phantom,))
            self.assertGreater(head(), duplicate)
            self.assertEqual(
                database.execute(
                    "SELECT COUNT(*) FROM relation_participants WHERE relation_id=?", (phantom,)
                ).fetchone()[0],
                0,
            )
        with self.storage.read_operation(self.request) as selected:
            self.assertEqual(selected.current_operation.read().identity, identity)

    def test_projection_key_move_and_delete_preserve_both_tombstone_heads(self):
        self._use_selected_retention()
        import sqlite3
        from contextlib import closing

        old, new = self.grant.authority_scope_digest, "sha256:" + "9" * 64
        with closing(sqlite3.connect(self.storage.provider.path, isolation_level=None)) as database:

            def revision(digest):
                return database.execute(
                    "SELECT revision FROM scoped_grant_fact_state WHERE authority_scope_digest=?",
                    (digest,),
                ).fetchone()[0]

            before = revision(old)
            database.execute(
                "UPDATE scoped_permission_grants SET authority_scope_digest=? "
                "WHERE authority_scope_digest=?",
                (new, old),
            )
            self.assertGreater(revision(old), before)
            created = revision(new)
            database.execute(
                "DELETE FROM scoped_permission_grants WHERE authority_scope_digest=?", (new,)
            )
            self.assertGreater(revision(new), created)
            database.execute("UPDATE local_identity_fact_state SET revision=9223372036854775807")
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("UPDATE local_identity_bindings SET principal_id=principal_id")

    def test_real_prior_schema_backfill_and_missing_head_cannot_reset_revision(self):
        import json
        import sqlite3
        from contextlib import closing
        from uuid import uuid4

        from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations

        migrations = load_migrations()
        end = next(
            index
            for index, migration in enumerate(migrations)
            if migration.name == "retained_fact_heads"
        )
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys=ON")
            run_migrations(database, migrations[:end])
            payload = json.dumps(dict(asdict(self.grant), risk_class=self.grant.risk_class.value))

            def append():
                database.execute(
                    "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
                    (str(uuid4()), "kernel.permission.scoped_granted", "test", payload),
                )

            append()
            self.assertEqual(run_migrations(database, migrations[: end + 1]), 1)
            self.assertEqual(
                database.execute("SELECT revision FROM scoped_grant_fact_state").fetchone()[0], 0
            )
            append()
            self.assertEqual(
                database.execute("SELECT revision FROM scoped_grant_fact_state").fetchone()[0], 1
            )
            database.execute("DELETE FROM scoped_grant_fact_state")
            with self.assertRaises(sqlite3.IntegrityError):
                append()

    def test_same_grant_getter_reuses_one_acquisition_in_unchanged_read_phase(self):
        self._use_selected_retention()
        from branespace.data_layer.transactions.fact_readers import FactComponents

        original = FactComponents.read
        for _ in range(2):
            with (
                self.storage.read() as selected,
                patch.object(FactComponents, "read", autospec=True, side_effect=original) as read,
            ):
                first = selected.grants.get_current_with_event_revision(**asdict(self.grant))
                second = selected.grants.get_current_with_event_revision(**asdict(self.grant))
                self.assertEqual(first, second)
                self.assertEqual(read.call_count, 1)

    def test_generic_completion_cannot_confirm_projection_only_grant_change(self):
        self._use_selected_retention()
        import sqlite3
        from contextlib import closing

        from branespace.app.services.relevance.maintenance.authorization import (
            MaintenanceAuthorizationRead,
            confirm_maintenance_authorization,
        )
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

        original = SQLiteProfilePreparationChangeReader.observe_current

        def mutate_before_confirmation(reader, *, cursor=None):
            with closing(sqlite3.connect(self.storage.provider.path)) as database, database:
                database.execute(
                    "UPDATE scoped_permission_grants SET status='revoked',revoked_at=granted_at "
                    "WHERE authority_scope_digest=?",
                    (self.grant.authority_scope_digest,),
                )
            return original(reader, cursor=cursor)

        with (
            patch.object(
                SQLiteProfilePreparationChangeReader, "observe_current", mutate_before_confirmation
            ),
            self.storage.read(confirm_completion=True) as selected,
        ):
            self.assertIsNotNone(
                selected.grants.get_current_with_event_revision(**asdict(self.grant))[0]
            )
            observation = MaintenanceAuthorizationRead(selected, self.grant)
        self.assertTrue(
            selected.read_completed_unchanged()
        )  # The generic storage-only contract remains intact.

        def repeat():
            with self.storage.read() as current:
                current.grants.get_current_with_event_revision(**asdict(self.grant))

        with self.assertRaises(ScopedPermissionGrantReadError):
            confirm_maintenance_authorization(observation, repeat)

    def test_only_closed_exact_grant_confirmation_replaces_release_read(self):
        self._use_selected_retention()
        from branespace.app.services.relevance.maintenance.authorization import (
            MaintenanceAuthorizationRead,
        )

        with self.storage.read_operation(self.request) as selected:
            exact = MaintenanceAuthorizationRead(selected, self.grant)
            foreign = MaintenanceAuthorizationRead(
                selected,
                replace(self.grant, authority_scope_digest="sha256:" + "a" * 64),
            )
        self.assertTrue(exact.confirmed_at_release())
        self.assertFalse(exact.confirmed_at_release())
        self.assertFalse(foreign.confirmed_at_release())

    def test_warm_closed_native_work_does_not_scan_unrelated_grant_events(self):
        self._use_selected_retention()
        import json
        import sqlite3
        from contextlib import closing
        from uuid import uuid4

        from branespace.data_layer.transactions.fact_readers import FactComponents

        with self.storage.read_operation(self.request):
            pass
        original = FactComponents.read
        work = []

        def measured(components, connection, sql, parameters):
            steps = 0

            def progress():
                nonlocal steps
                steps += 1
                return 0

            native = connection.native_for_validation()
            native.set_progress_handler(progress, 1)
            try:
                return original(components, connection, sql, parameters)
            finally:
                native.set_progress_handler(None, 0)
                work.append(steps)

        with (
            patch.object(FactComponents, "read", measured),
            self.storage.read_operation(self.request),
        ):
            pass
        before, work = sum(work), []
        with closing(sqlite3.connect(self.storage.provider.path)) as database, database:
            payload = json.dumps(
                dict(
                    asdict(self.grant),
                    risk_class=self.grant.risk_class.value,
                    caller_plugin_id="unrelated.work.probe",
                )
            )
            database.executemany(
                "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
                [
                    (str(uuid4()), "kernel.permission.scoped_granted", "test", payload)
                    for _ in range(512)
                ],
            )
        with (
            patch.object(FactComponents, "read", measured),
            self.storage.read_operation(self.request),
        ):
            pass
        # A new current canonical head can change a bounded branch by a handful
        # of VM instructions. The old WHERE gate added >7,000 per 512 unrelated rows.
        self.assertLessEqual(sum(work), before + 100)
        self.assertEqual(len(work), 2)


class SQLiteProjectionWriterConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.case = SQLiteProjectionCurrentTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case._use_selected_retention()

    def journal(self):
        record = self.case.record
        return ProjectionOperationRecord(
            record.job_id,
            record.inflight_operation,
            "sha256:" + "a" * 64,
            None,
            ProjectionOperationState.RESERVED,
            False,
            0,
            None,
        )

    @contextmanager
    def acquisitions(self):
        acquired = []
        original = ConnectionOwner.lease

        @contextmanager
        @wraps(original)
        def observed(owner, *args, **kwargs):
            acquired.append(owner)
            with original(owner, *args, **kwargs) as connection:
                yield connection

        with patch.object(ConnectionOwner, "lease", observed):
            yield acquired

    def test_writer_confirms_on_one_connection_and_releases_committed_journal(self):
        case, journal = self.case, self.journal()
        original, reads = CurrentOperationReader.read, []

        def observe(reader, connection, *, cursor=None, retention=None):
            reads.append((connection, cursor))
            return original(reader, connection, cursor=cursor, retention=retention)

        with patch.object(CurrentOperationReader, "read", observe), self.acquisitions() as acquired:
            with case.storage.provider.projection_operation_session(
                case.request,
                expected_history=case.storage.history,
            ) as (session, scope, current):
                session.relevance_journal.save(record=journal, previous=None, scope=scope)
                self.assertEqual(current.refresh().durable, case.record)
            self.assertEqual(len(acquired), 1)
        self.assertEqual(len(reads), 3)
        self.assertTrue(all(connection is reads[0][0] for connection, _ in reads))
        self.assertIsNotNone(reads[-1][1])
        with case.storage.read() as selected:
            self.assertEqual(
                selected.source.session.relevance_journal.get(
                    job_id=case.record.job_id,
                    operation_id=case.record.inflight_operation.operation_id,
                ),
                journal,
            )
        with self.assertRaises(TransactionScopeError):
            current.read()
        self.assertFalse(current.unchanged())

    def test_confirmation_rolled_back_dml_rejects_and_rolls_back_journal(self):
        case, original, mutations = self.case, CurrentOperationReader.read, []

        def mutate(reader, connection, *, cursor=None, retention=None):
            if cursor is not None:
                connection.execute("SAVEPOINT projection_confirmation_probe").close()
                changed = connection.execute(
                    "UPDATE scoped_permission_grants SET granted_at=granted_at "
                    "WHERE authority_scope_digest=?",
                    (case.grant.authority_scope_digest,),
                )
                try:
                    self.assertEqual(changed.rowcount, 1)
                finally:
                    changed.close()
                connection.execute("ROLLBACK TO projection_confirmation_probe").close()
                connection.execute("RELEASE projection_confirmation_probe").close()
                mutations.append(True)
            return original(reader, connection, cursor=cursor, retention=retention)

        with (
            patch.object(CurrentOperationReader, "read", mutate),
            self.assertRaises(TransactionScopeError),
            case.storage.provider.projection_operation_session(
                case.request,
                expected_history=case.storage.history,
            ) as (session, scope, _),
        ):
            session.relevance_journal.save(record=self.journal(), previous=None, scope=scope)
        self.assertEqual(mutations, [True])
        with case.storage.read() as selected:
            self.assertIsNone(
                selected.source.session.relevance_journal.get(
                    job_id=case.record.job_id,
                    operation_id=case.record.inflight_operation.operation_id,
                )
            )

    def test_explicit_independent_confirmation_keeps_its_separate_lease(self):
        case = self.case
        provider = case.storage.provider

        def confirmation(history):
            return SQLiteProfilePreparationChangeReader(
                provider.path,
                expected_identity=provider.expected_identity,
                expected_revision=provider.expected_revision,
                expected_history=history,
                connection_owner=provider.connection_owner,
                confirmation=True,
            )

        with self.acquisitions() as acquired:
            with projection_operation_session(
                provider,
                case.request,
                dialect="sqlite",
                confirmation_factory=confirmation,
                expected_history=case.storage.history,
            ) as (_, _, current):
                self.assertEqual(current.read().durable, case.record)
            self.assertEqual(len(acquired), 2)

    def test_read_requires_independent_confirmation_before_opening_a_phase(self):
        case = self.case
        with (
            patch.object(type(case.storage.provider), "phase_session") as phase,
            self.assertRaisesRegex(ValueError, "requires independent confirmation"),
            projection_operation_session(
                case.storage.provider,
                case.request,
                dialect="sqlite",
                readonly=True,
                confirmation_factory=None,
                expected_history=case.storage.history,
            ),
        ):
            self.fail("A read phase without independent confirmation must be refused.")
        phase.assert_not_called()


class SQLiteAdmissionWorkTests(unittest.TestCase):
    def test_current_admission_work_does_not_scan_prior_history_receipts(self):
        from branespace.data_layer.sqlite.runtime.history import read_current_admission
        from tests.integration.substrate.restore.native.test_history import (
            SQLiteStorageHistoryTests,
        )

        history_fixture = SQLiteStorageHistoryTests("runTest")
        history_fixture.setUp()
        self.addCleanup(history_fixture.doCleanups)
        history = history_fixture.enroll()

        def measure():
            steps = 0

            def progress():
                nonlocal steps
                steps += 1
                return 0

            # The actual transition writer preserves every canonical receipt,
            # graph and immutable event; only the admitted current history changes.
            with history_fixture.transactions.transaction():
                history_fixture.connection.set_progress_handler(progress, 1)
                try:
                    current = read_current_admission(
                        history_fixture.connection, expected_history=history
                    )
                finally:
                    history_fixture.connection.set_progress_handler(None, 0)
            self.assertEqual(current.history, history)
            return steps

        for _ in range(32):
            history = history_fixture.publish_next(history)
        before = measure()
        for _ in range(480):
            history = history_fixture.publish_next(history)
        self.assertLessEqual(measure(), before + 64)


if __name__ == "__main__":
    unittest.main()
