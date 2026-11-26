from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogCompareAndSetLost,
    CatalogPersistenceUnavailable,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.operations import CatalogOperationRecord
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    save_client_selection,
    stage_gateway,
)
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"


class CatalogOperationPersistenceTests(unittest.TestCase):
    def setUp(self):
        # Corruption cases must not leave canonical events in another test's home.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, plugins = stage_gateway(
            self.root, include_sources=True, include_catalog_caller=True
        )
        self.roots = (plugins,)
        self.prepare_catalog_participant()

    def prepare_catalog_participant(self):
        # Each mounted runtime owns its loading result until stop. Reusing a
        # previous case's closed owner must not authorize another mount.
        self.runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
        self.mounted = mount_plugin_runtime(
            home=self.home, loading_result=self.runtime, source_roots=self.roots
        )
        self.authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.addCleanup(self.authority.close)
        self.connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + ".public",
            display_name="Disposable source",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        query = {
            "source_id": OWNER + ".source.public",
            "connection_id": self.connection.connection_id,
        }
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        self.inspection = self.authority.inspect(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        catalog_grant_command(
            self.authority,
            action="authorize",
            authority_requirement_id=self.inspection.authority_requirement_id,
        )
        with closing(connect_existing_database(database_path(self.home))) as database:
            _, connection_revision = SQLiteConnectionStore(database).get_active_with_event_revision(
                self.connection.connection_id
            )
            grant, grant_revision = SQLiteScopedPermissionGrantStore(
                database
            ).get_current_with_event_revision(**asdict(self.inspection.grant))
        self.record = CatalogOperationRecord(
            {
                "schema_id": "agent.tool.catalog_operation.v1",
                "schema_version": 1,
                "operation_id": str(uuid.uuid4()),
                "authority_scope": grant.authority_scope,
                "risk_class": grant.risk_class.value,
                "connection_id": self.connection.connection_id,
                "connection_revision": connection_revision,
                "grant_event_revision": grant_revision,
                "request_commitment_digest": McpCatalogReadRequest({"schema_version": 1}).digest,
                "issued_at_epoch_ms": 1_000_000,
                "deadline_epoch_ms": 1_060_000,
                "nonce": str(uuid.uuid4()),
                "credential_fences": {
                    "credential_revision": None,
                    "access_token_release_seal_digest": None,
                    "credential_use_fence_digest": None,
                },
            }
        )

    def mutate(self, method, **fields):
        with closing(connect_existing_database(database_path(self.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                return getattr(store, method)(scope=scope, **fields)

    def read(self):
        with closing(connect_existing_database(database_path(self.home))) as database:
            return SQLiteCatalogOperationStore(
                database, transactions=SQLiteUnitOfWork(database)
            ).get(self.record.payload["operation_id"])

    def reserve(self):
        return self.mutate("reserve", record=self.record)

    def dispatch(self, expected):
        return self.mutate(
            "mark_dispatch_started", expected=expected, dispatched_at_epoch_ms=1_000_001
        )

    def test_admitted_reservation_publishes_the_exact_causal_graph_in_one_write(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider = sqlite_storage_provider(self.home)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
            meter.enabled(),
            meter.measure("reservation"),
        ):
            result = session.catalog_operations.reserve(scope=scope, record=self.record)
        writes = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and any(
                "/graph_sets/command.py:" in site and site.endswith(":write_graph")
                for site in call["sites"]
            )
            and not any(site.endswith(":_receipt") for site in call["sites"])
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.read(), result)
        self.assertEqual(self.dispatch(result).record, result.record)

    def test_latest_catalog_set_aligns_holes_duplicates_and_chunk_crossings(self):
        reserved = self.reserve()
        selector = (
            self.record.payload["authority_scope"]["remote_source_id"],
            self.record.payload["connection_id"],
        )
        missing = tuple((f"missing-source-{index}", selector[1]) for index in range(9))
        selectors = (*missing, selector, missing[1], selector)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            statements = []
            database.set_trace_callback(statements.append)
            self.assertEqual(store.latest_for_sources(()), ())
            result = store.latest_for_sources(selectors)
        self.assertEqual(result, (None,) * 9 + (reserved, None, reserved))
        self.assertEqual(sum(" AS head_0" in sql for sql in statements), 2)

    def test_reserve_dispatch_complete_observation_and_reopen_exact_causal_history(self):
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("journal did DNS")):
            reserved = self.reserve()
            self.assertEqual(self.read(), reserved)
            dispatched = self.dispatch(reserved)
            with self.assertRaises(CatalogCompareAndSetLost):
                self.dispatch(reserved)
            response = McpCatalogReadResponse.from_definitions([])
            observed = self.mutate(
                "observe",
                expected=dispatched,
                response=response,
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            )
        self.assertEqual(last_event_sequence(self.home), before + 3)
        self.assertEqual(self.read(), observed)
        self.assertEqual(observed.state, "observed")
        self.assertEqual(observed.revision, 3)
        self.assertEqual(observed.terminal_fact["expires_at_epoch_ms"], 1_300_002)
        with closing(connect_existing_database(database_path(self.home))) as database:
            relation = SQLiteRelationStore(database).get_relation(
                self.record.payload["operation_id"]
            )
            self.assertEqual(
                [part.role for part in relation.participants],
                ["operation", "connection", "grant", "reservation"],
            )
            events = SQLiteEventStore(database).list_events_by_type(
                event_types=(
                    "kernel.agent_tool.catalog.reserved",
                    "kernel.agent_tool.catalog.dispatch_started",
                    "kernel.agent_tool.catalog.observed",
                )
            )
        encoded = repr(events)
        self.assertNotIn("https://", encoded)
        self.assertNotIn("catalog_canonical_json", encoded)
        self.assertNotIn("secret_refs", encoded)
        with self.assertRaises(CatalogCompareAndSetLost):
            self.reserve()

    def test_interrupted_dispatched_prefix_survives_rebuild_and_rejection_never_claims_no_request(
        self,
    ):
        reserved = self.reserve()
        dispatched = self.dispatch(reserved)
        catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.inspection.authority_requirement_id,
        )
        self.assertEqual(self.read(), dispatched)
        before = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            database.execute(
                "DELETE FROM relations WHERE id = ?", (self.record.payload["operation_id"],)
            )
            database.commit()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read()
        rebuilt = self.mutate("rebuild", operation_id=self.record.payload["operation_id"])
        self.assertEqual(rebuilt, dispatched)
        self.assertEqual(last_event_sequence(self.home), before)
        rejected = self.mutate("reject", expected=rebuilt, diagnostic_code="authorization_required")
        self.assertEqual(rejected.state, "rejected")
        self.assertTrue(rejected.dispatched)
        self.assertEqual(self.read(), rejected)
        with self.assertRaises(ValueError):
            self.mutate("reject", expected=rejected, diagnostic_code="authorization_required")

    def test_saved_revision_resolves_only_its_complete_canonical_observation(self):
        observed = self.mutate(
            "observe",
            expected=self.dispatch(self.reserve()),
            response=McpCatalogReadResponse.from_definitions([]),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        revision = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            self.assertEqual(store.observation_at(revision), observed)
            for invalid in (
                True,
                0,
                -1,
                2**63,
                str(revision),
                float(revision),
                revision - 1,
                revision - 2,
                revision + 1,
            ):
                with (
                    self.subTest(invalid=invalid),
                    self.assertRaises(CatalogPersistenceUnavailable),
                ):
                    store.observation_at(invalid)
            database.execute(
                "DELETE FROM relations WHERE id = ?", (self.record.payload["operation_id"],)
            )
            database.commit()
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.observation_at(revision)
        self.assertEqual(last_event_sequence(self.home), revision)

    def test_connection_change_after_reservation_blocks_dispatch_without_consuming_prefix(self):
        reserved = self.reserve()
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Edited",
            settings={"endpoint": "https://mcp.example/other"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        self.assertEqual(self.read(), reserved)
        self.assertEqual(last_event_sequence(self.home), before)
        rejected = self.mutate(
            "reject", expected=reserved, diagnostic_code="authorization_required"
        )
        self.assertFalse(rejected.dispatched)
        self.assertEqual(rejected.revision, 2)

    def test_readiness_rejects_foreign_lineage_and_corruption_without_fallback(self):
        response = McpCatalogReadResponse.from_definitions([])
        original = self.mutate(
            "observe",
            expected=self.dispatch(self.reserve()),
            response=response,
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        revision = last_event_sequence(self.home)
        foreign = CatalogOperationPersistenceTests()
        self.addCleanup(foreign.doCleanups)
        # This participant intentionally shares this test's canonical history.
        foreign.home, foreign.roots = self.home, self.roots
        foreign.prepare_catalog_participant()
        foreign.mutate(
            "observe",
            expected=foreign.dispatch(foreign.reserve()),
            response=response,
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        foreign_revision = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            statements = []
            database.set_trace_callback(statements.append)
            try:
                result = store.saved_observation_with_readiness(revision)
            finally:
                database.set_trace_callback(None)
            self.assertEqual(result, (original, revision, original))
            for fragment in ("SELECT later.sequence", "SELECT later.payload_json"):
                query = next(sql for sql in statements if fragment in " ".join(sql.split()))
                plan = database.execute("EXPLAIN QUERY PLAN " + query).fetchall()
                self.assertTrue(
                    any(
                        "SEARCH reserved USING INDEX agent_tool_catalog_operation_lineage (<expr>=?)"
                        in row[3]
                        for row in plan
                    ),
                    plan,
                )
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.saved_observation_with_readiness(
                    revision, readiness_revision=foreign_revision
                )
        self.record = CatalogOperationRecord(
            dict(self.record.payload)
            | {"operation_id": str(uuid.uuid4()), "nonce": str(uuid.uuid4())}
        )
        pending = self.dispatch(self.reserve())
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            self.assertEqual(
                store.saved_observation_with_readiness(revision), (original, revision, original)
            )
        refreshed = self.mutate(
            "observe",
            expected=pending,
            response=response,
            observed_at_epoch_ms=1_000_003,
            response_admission_digest=None,
        )
        readiness_revision = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            with patch.object(store, "_require_recipient", wraps=store._require_recipient) as check:
                self.assertEqual(
                    store.saved_observation_with_readiness(revision),
                    (original, readiness_revision, refreshed),
                )
                self.assertEqual(check.call_count, 1)
                self.assertEqual(check.call_args.args[0], original.record)
            with (
                patch.object(store, "_require_recipient", side_effect=ValueError("invalidated")),
                self.assertRaises(CatalogPersistenceUnavailable),
            ):
                store.saved_observation_with_readiness(revision)
            database.execute(
                "DELETE FROM relations WHERE id = ?", (self.record.payload["operation_id"],)
            )
            database.commit()
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.saved_observation_with_readiness(revision)

    def test_revoke_and_regrant_of_same_scope_invalidates_prepared_operation_revision(self):
        reserved = self.reserve()
        command = {
            "authority_requirement_id": self.inspection.authority_requirement_id,
        }
        catalog_grant_command(self.authority, action="revoke", **command)
        catalog_grant_command(self.authority, action="authorize", **command)
        before = last_event_sequence(self.home)
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.read().state, "reserved")

    def test_revocation_after_dispatch_blocks_observation_but_retains_possibly_sent_prefix(self):
        dispatched = self.dispatch(self.reserve())
        catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.inspection.authority_requirement_id,
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.mutate(
                "observe",
                expected=dispatched,
                response=McpCatalogReadResponse.from_definitions([]),
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            )
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertTrue(self.read().dispatched)

    def test_relation_failure_rolls_back_event_and_brane_even_if_owner_catches_it(self):
        before = last_event_sequence(self.home)
        original = SQLiteRelationStore.create_relation

        def fail(store, **fields):
            original(store, **fields)
            raise RuntimeError("fixture relation acknowledgement lost")

        with closing(connect_existing_database(database_path(self.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                with (
                    patch.object(SQLiteRelationStore, "create_relation", fail),
                    self.assertRaises(RuntimeError),
                ):
                    store.reserve(scope=scope, record=self.record)
                self.assertIsNone(store.get(self.record.payload["operation_id"]))
        self.assertEqual(last_event_sequence(self.home), before)

    def test_forged_or_repeated_canonical_transition_cannot_rebuild_or_grant_retry(self):
        reserved = self.reserve()
        self.dispatch(reserved)
        with closing(connect_existing_database(database_path(self.home))) as database:
            events = SQLiteEventStore(database)
            original = events.list_events_by_type(
                event_types=("kernel.agent_tool.catalog.dispatch_started",)
            )[-1]
            # Simulate canonical corruption outside the normal current-state
            # projector, which now rejects the repeated transition on append.
            with patch(
                "branespace.data_layer.sqlite.substrate.events.store.project_resource_event"
            ):
                events.append(
                    event_type=original.event_type,
                    source=original.source,
                    actor_id=None,
                    payload=original.payload,
                )
            database.commit()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.mutate("rebuild", operation_id=self.record.payload["operation_id"])

    def test_adjacency_tamper_is_rejected_and_rebuild_restores_only_projection(self):
        reserved = self.reserve()
        identity = self.record.payload["operation_id"]
        before = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            self.assertEqual(
                database.execute(
                    "SELECT COUNT(*) FROM relation_adjacency WHERE relation_id = ?", (identity,)
                ).fetchone()[0],
                12,
            )
            database.execute("DELETE FROM relation_adjacency WHERE relation_id = ?", (identity,))
            database.commit()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read()
        self.assertEqual(self.mutate("rebuild", operation_id=identity), reserved)
        self.assertEqual(last_event_sequence(self.home), before)
        with closing(connect_existing_database(database_path(self.home))) as database:
            self.assertEqual(
                database.execute(
                    "SELECT COUNT(*) FROM relation_adjacency WHERE relation_id = ?", (identity,)
                ).fetchone()[0],
                12,
            )

    def test_second_connection_cannot_consume_a_dispatch_prefix_seen_before_first_writer(self):
        reserved = self.reserve()
        with closing(connect_existing_database(database_path(self.home))) as second:
            transactions = SQLiteUnitOfWork(second)
            store = SQLiteCatalogOperationStore(second, transactions=transactions)
            stale = store.get(self.record.payload["operation_id"])
            dispatched = self.dispatch(reserved)
            before = last_event_sequence(self.home)
            with transactions.transaction() as scope:
                with self.assertRaises(CatalogCompareAndSetLost):
                    store.mark_dispatch_started(
                        scope=scope, expected=stale, dispatched_at_epoch_ms=1_000_002
                    )
                self.assertEqual(store.get(self.record.payload["operation_id"]), dispatched)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_currentness_and_causal_parent_checks_reject_unrelated_event_coordinates(self):
        altered = CatalogOperationRecord(
            dict(self.record.payload)
            | {
                "connection_revision": self.record.payload["grant_event_revision"],
            }
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.mutate("reserve", record=altered)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertIsNone(self.read())
        with closing(connect_existing_database(database_path(self.home))) as database:
            plan = database.execute(
                """EXPLAIN QUERY PLAN SELECT * FROM events WHERE event_type IN (
                    'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                    'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
                    AND json_extract(payload_json, '$.operation_id') = ? ORDER BY sequence LIMIT 4""",
                (self.record.payload["operation_id"],),
            ).fetchall()
            self.assertTrue(any("agent_tool_catalog_operation_lineage" in row[3] for row in plan))
