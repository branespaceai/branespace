"""Actual selected PostgreSQL readonly retention; native heads remain mandatory."""

import json
import os
import unittest
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.data_layer.common.transactions.fact_readers import FactComponents
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.extensions.composition import (
    PostgreSQLPluginConfigurationProofProvider,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


@contextmanager
def native_counts():
    import psycopg

    counts = Counter()
    original, read = psycopg.Cursor.execute, FactComponents.read

    def execute(cursor, query, *args, **kwargs):
        if isinstance(query, str):
            text = " ".join(query.split())
            if text.startswith("SELECT scope_id, value_json, created_at, updated_at FROM settings"):
                counts["settings_payload"] += 1
            if text.startswith("SELECT (SELECT revision FROM settings_fact_state"):
                counts["settings_head"] += 1
        return original(cursor, query, *args, **kwargs)

    def facts(components, *args, **kwargs):
        rows = read(components, *args, **kwargs)
        for row in rows:
            role = row["record_role"]
            if role.startswith("identity_"):
                counts["identity_payload_rows"] += 1
            elif role == "operation_grant":
                counts["grant_payload_rows"] += 1
            elif role in ("retention_identity", "retention_grant"):
                counts[role + "_rows"] += 1
        return rows

    with (
        patch.object(psycopg.Cursor, "execute", execute),
        patch.object(FactComponents, "read", facts),
    ):
        yield counts


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLRetainedValueTests(PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        history = self.enroll()
        revision = CoreStorageRevision(self.identity, 1, "2" * 64, self.identity.bootstrap_digest)
        self.selected = replace(self.provider(history), expected_revision=revision)
        self.configuration = PostgreSQLPluginConfigurationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            connection_owner=self.connections,
        )
        self.plugin = "fixture.p" + uuid4().hex

    def write_setting(self, plugin, label):
        with self.selected.session() as session, session.transaction():
            session.settings.upsert(
                plugin_id=plugin,
                plugin_version="1.0.0",
                manifest_digest="sha256:" + "a" * 64,
                revision=str(uuid4()),
                settings={"label": label},
            )

    def raw_setting(self, label):
        envelope = {
            "revision": str(uuid4()),
            "plugin_version": "1.0.0",
            "manifest_digest": "sha256:" + "a" * 64,
            "settings": {"label": label},
        }
        with open_connection(self.runtime) as connection:
            connection.execute(
                "UPDATE settings SET value_json=%s WHERE scope_type=%s AND scope_id=%s AND key=%s",
                (
                    json.dumps(envelope),
                    PLUGIN_SETTINGS_SCOPE_TYPE,
                    self.plugin,
                    PLUGIN_SETTINGS_DOCUMENT_KEY,
                ),
            ).close()

    def setting(self, provider=None):
        with (provider or self.selected).session(readonly=True) as session, session.read_snapshot():
            return session.settings.get(plugin_id=self.plugin)

    def test_settings_share_owner_and_invalidate_only_exact_source_coordinate(self):
        self.write_setting(self.plugin, "A")
        with native_counts() as counts:
            first = self.setting()
        self.assertEqual((counts["settings_payload"], counts["settings_head"]), (1, 1))
        with native_counts() as counts:
            self.assertEqual(self.setting(self.configuration), first)
        self.assertEqual((counts["settings_payload"], counts["settings_head"]), (0, 1))
        self.write_setting("fixture.other", "unrelated")
        with native_counts() as counts:
            self.assertEqual(self.setting(), first)
        self.assertEqual(counts["settings_payload"], 0)
        self.raw_setting("independent")
        with native_counts() as counts:
            changed = self.setting()
        self.assertEqual(changed.settings["label"], "independent")
        self.assertEqual(counts["settings_payload"], 1)
        with open_connection(self.runtime) as connection:
            connection.execute(
                "DELETE FROM settings WHERE scope_type=%s AND scope_id=%s AND key=%s",
                (PLUGIN_SETTINGS_SCOPE_TYPE, self.plugin, PLUGIN_SETTINGS_DOCUMENT_KEY),
            ).close()
        with native_counts() as counts:
            self.assertIsNone(self.setting())
            self.assertIsNone(self.setting(self.configuration))
        self.assertEqual((counts["settings_payload"], counts["settings_head"]), (0, 2))
        self.write_setting(self.plugin, "recreated")
        self.assertEqual(self.setting().settings["label"], "recreated")
        with open_connection(self.operator) as connection:
            connection.execute(
                "DELETE FROM settings_fact_state WHERE scope_type=%s AND scope_id=%s AND setting_key=%s",
                (PLUGIN_SETTINGS_SCOPE_TYPE, self.plugin, PLUGIN_SETTINGS_DOCUMENT_KEY),
            ).close()
        with self.assertRaises(ValueError), native_counts() as counts:
            self.setting()
        self.assertEqual(counts["settings_payload"], 0)

    def test_old_snapshot_late_fill_and_failed_completion_do_not_publish_stale_values(self):
        self.write_setting(self.plugin, "A")
        with (
            self.assertRaisesRegex(RuntimeError, "injected completion"),
            self.selected.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            session.settings.get(plugin_id=self.plugin)
            raise RuntimeError("injected completion")
        with (
            self.selected.session(readonly=True) as session,
            session.read_snapshot(),
            native_counts() as counts,
        ):
            old = session.settings.get(plugin_id=self.plugin)
            self.assertEqual(counts["settings_payload"], 1)
            self.raw_setting("B")
            self.assertEqual(self.setting().settings["label"], "B")
            self.assertEqual(session.settings.get(plugin_id=self.plugin), old)
        with native_counts() as counts:
            self.assertEqual(self.setting().settings["label"], "B")
        self.assertEqual(counts["settings_payload"], 0)

    def test_ordinary_identity_and_exact_grant_reuse_canonical_payloads(self):
        authority = {"schema_version": 1, "fixture": "retained"}
        grant = ScopedPermissionGrant(
            self.plugin,
            "fixture.effect",
            "low",
            "fixture.scope.v1",
            scoped_authority_scope_digest(authority),
        )
        with self.selected.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
        with self.selected.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(**asdict(grant), authority_scope=authority, actor_id=None)

        def observe():
            with self.selected.session(readonly=True) as session, session.read_snapshot():
                return (
                    session.local_identity.read(),
                    session.scoped_permissions.get_current_with_event_revision(**asdict(grant)),
                )

        with native_counts() as cold:
            first = observe()
        self.assertEqual(first[0], identity)
        self.assertGreater(cold["identity_payload_rows"], 0)
        self.assertEqual(cold["grant_payload_rows"], 1)
        self.write_setting("fixture.unrelated", "B")
        with native_counts() as warm:
            self.assertEqual(observe(), first)
        self.assertEqual((warm["identity_payload_rows"], warm["grant_payload_rows"]), (0, 0))
        self.assertEqual((warm["retention_identity_rows"], warm["retention_grant_rows"]), (1, 1))
        with open_connection(self.runtime) as connection:
            connection.execute(
                "UPDATE branes SET created_at=created_at WHERE id=%s", (identity.principal_id,)
            ).close()
        with native_counts() as changed:
            self.assertEqual(observe(), first)
        self.assertGreater(changed["identity_payload_rows"], 0)
        self.assertEqual(changed["grant_payload_rows"], 0)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLCurrentWorkTests(PostgreSQLRestoreFixture):
    def test_closed_current_work_excludes_other_sources_and_prior_history(self):
        from types import SimpleNamespace

        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from tests.integration.relevance.performance.test_native_operation_current import (
            NativeCurrentContract,
            OracleFrozenWorkTests,
        )

        history = self.enroll()
        template = self.transition(
            history, SimpleNamespace(history_id=history.history_id, generation=1)
        )
        self.provider = self.provider(history)
        self.permission = lambda session: NativeCurrentContract.permission(self, session)
        NativeCurrentContract.arrange_current(self)
        reads, stages, previous_expression_controls = [], {}, []
        compare_previous = False
        original = FactComponents.read

        def explain(connection, statement, parameters):
            # The extra execution observes this exact SELECT in the same native
            # snapshot. It is instrumentation, not an ordinary dispatch saving.
            with connection.execute(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, parameters
            ) as cursor:
                observed = cursor.fetchone()["QUERY PLAN"][0]
            plan = observed["Plan"]
            nodes, visited, source_nodes = [plan], 0, []
            while nodes:
                node = nodes.pop()
                visited += node.get("Actual Loops", 0) * (
                    node.get("Actual Rows", 0)
                    + node.get("Rows Removed by Filter", 0)
                    + node.get("Rows Removed by Join Filter", 0)
                    + node.get("Rows Removed by Index Recheck", 0)
                )
                if node.get("Relation Name") in {
                    "relevance_host_projection_coordination",
                    "core_storage_history_receipts",
                    "events",
                    "relations",
                    "relation_participants",
                }:
                    source_nodes.append(
                        {
                            key: node[key]
                            for key in (
                                "Node Type",
                                "Relation Name",
                                "Index Name",
                                "Actual Rows",
                                "Actual Loops",
                                "Rows Removed by Filter",
                                "Shared Hit Blocks",
                                "Shared Read Blocks",
                            )
                            if key in node
                        }
                    )
                nodes.extend(node.get("Plans", ()))
            return {
                "logical_buffers": plan["Shared Hit Blocks"] + plan["Shared Read Blocks"],
                "executed_tuple_visits": visited,
                "spill_blocks": plan["Temp Read Blocks"] + plan["Temp Written Blocks"],
                "execution_ms": observed["Execution Time"],
                "source_nodes": source_nodes,
            }

        def measured(component, connection, statement, parameters):
            result = original(component, connection, statement, parameters)
            reads.append(explain(connection, statement, parameters))
            if compare_previous:
                prior = statement.replace(
                    "authorization_json::jsonb #>> '{source_plugin_id}'",
                    "authorization_json::jsonb->>'source_plugin_id'",
                )
                self.assertNotEqual(prior, statement)
                previous_expression_controls.append(explain(connection, prior, parameters))
            return result

        def sample(*, suffix=False):
            start = len(reads)
            with self.provider.projection_operation_session(
                self.request, readonly=True, expected_history=self.history
            ) as (_, _, observation):
                facts = observation.read()
                self.assertEqual(facts.durable, self.record)
                self.assertIsNone(facts.frozen)
                self.assertEqual(facts.identity, self.local_identity)
                self.assertEqual(facts.grant.to_grant(), self.grant)
            if suffix:
                # A real unrelated committed event still requires the suffix
                # proof; only an equal observed frontier can skip that probe.
                with self.provider.session() as session, session.transaction():
                    session.events.append(
                        event_type="fixture.unrelated.v1",
                        source="fixture",
                        actor_id="fixture",
                        payload={},
                    )
            self.assertTrue(observation.unchanged())
            return tuple(reads[start:])

        def capture(stage, *, suffix=False):
            sample(suffix=suffix)  # Populate only legitimate same-owner retained facts.
            stages[stage] = tuple(sample(suffix=suffix) for _ in range(3))
            self.assertTrue(all(len(item) == 2 for item in stages[stage]))
            print("PostgreSQL closed work " + json.dumps({stage: stages[stage]}), flush=True)

        def require_bounded(first, last):
            for position in range(2):
                for metric, allowance in (("logical_buffers", 32), ("executed_tuple_visits", 64)):
                    before = max(sample[position][metric] for sample in stages[first])
                    after = max(sample[position][metric] for sample in stages[last])
                    self.assertGreater(before, 0)
                    self.assertLessEqual(after, before + allowance, (first, last, position, metric))
                self.assertTrue(
                    all(sample[position]["spill_blocks"] == 0 for sample in stages[last])
                )

        with patch.object(FactComponents, "read", measured):
            capture("source_b_0")
            # This existing fixture writer uses only the shared storage ports;
            # composing it does not construct an Oracle fixture or connection.
            OracleFrozenWorkTests.add_frozen(self, 0, 32)
            compare_previous = True
            capture("source_b_32")
            compare_previous = False
            print(
                "PostgreSQL previous expression control "
                + json.dumps(previous_expression_controls),
                flush=True,
            )
            require_bounded("source_b_0", "source_b_32")
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                store = session.relevance_projections
                source = {
                    key: self.record.authorization.payload[key]
                    for key in ("source_authority_id", "source_corpus_id", "source_plugin_id")
                }
                selected_provider = {
                    key: self.record.authorization.payload[key]
                    for key in ("provider_id", "provider_plugin_id")
                }
                self.assertEqual(store.get_build_for_source(**source), self.record)
                self.assertIsNone(store.get_outcome_unknown_for_source(**source))
                self.assertEqual(store.get_latest_for_source(**source), self.record)
                self.assertEqual(
                    store.get_latest_for_source_provider(**source, **selected_provider), self.record
                )
                self.assertIsNone(store.get_promoted_for_source(**source, **selected_provider))
            OracleFrozenWorkTests.add_frozen(self, 32, 512)
            capture("source_b_512")
            require_bounded("source_b_32", "source_b_512")

            with open_connection(self.operator) as connection:
                transactions = PostgreSQLUnitOfWork(connection)
                store = PostgreSQLHistoryStore(connection, transactions)

                def advance(count):
                    for _ in range(count):
                        with transactions.transaction() as scope:
                            head = connection.execute(
                                "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
                            ).fetchone()
                            transition = replace(
                                template,
                                restore_id=str(uuid4()),
                                departed_history_id=self.history.history_id,
                                backup_history_id=self.history.history_id,
                                backup_event_id=head["id"],
                                backup_event_sequence=head["sequence"],
                                history_id=str(uuid4()),
                            )
                            self.history = store.publish(transition, scope=scope)
                    self.provider = replace(self.provider, expected_history=self.history)

                advance(32)
                capture("history_32")
                capture("history_32_suffix", suffix=True)
                advance(480)
                capture("history_512")
                require_bounded("history_32", "history_512")
                capture("history_512_suffix", suffix=True)
                require_bounded("history_32_suffix", "history_512_suffix")
