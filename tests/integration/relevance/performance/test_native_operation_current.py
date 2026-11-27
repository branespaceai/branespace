"""Real native composite operation reads in explicitly disposable fixtures."""

import os
import unittest
from dataclasses import asdict
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.storage import fixture
from tests.integration.relevance.storage.test_projection_journal import (
    RECOVERY_DIGEST,
    ProjectionJournalContract,
    ProjectionWriterConfirmationContract,
    assert_sqlite_independent_confirmation_after_snapshot_cleanup,
)
from tests.integration.substrate.restore.oracle import fixture as oracle_selected_fixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


def freeze_operation(provider, record):
    with provider.session() as session, session.transaction():
        return session.relevance_projections.freeze_after_unknown_provider_effect(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=record.lifecycle_state,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            expected_inflight_operation=record.inflight_operation,
            terminal_provider_outcome_digest=RECOVERY_DIGEST,
            now=NOW,
        )


def append_abandonment(provider, record):
    with provider.session() as session, session.transaction() as scope:
        return session.relevance_projections.append_abandonment(
            scope=scope,
            record=record,
            failure_id=str(uuid4()),
            failure_revision=1,
            request_digest=RECOVERY_DIGEST,
            provider_receipt_digest="sha256:" + "6" * 64,
            provider_runtime_artifact_digest="sha256:" + "7" * 64,
        )


def read_source_frozen(session, record):
    return session.relevance_projections.get_outcome_unknown_for_source(
        **{
            name: record.authorization.payload[name]
            for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        }
    )


class NativeCurrentContract(ProjectionWriterConfirmationContract):
    def arrange_current(self):
        payload = {"schema_version": 1, "fixture": "native-current"}
        self.grant = relevance_host_projection_maintenance_grant(
            authority_scope_digest=scoped_authority_scope_digest(payload)
        )
        selected = metadata(1, maintenance_authority_scope_digest=self.grant.authority_scope_digest)
        with self.provider.session() as session, session.transaction() as scope:
            self.local_identity = initialize_local_identity_in_session(session, scope=scope)
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            store = session.relevance_projections
            record = store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=2,
                now=NOW,
            )
            record = store.acquire(
                job_id=job.id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=NOW,
            )
            self.record = ProjectionJournalContract.open_operation(
                self, store, record, RelevanceHostProjectionOperationKind.APPLY
            )
            self.permission(session).grant_in_current_transaction(
                **asdict(self.grant), authority_scope=payload, scope=scope, actor_id="fixture"
            )
        reader = self.provider.preparation_reader()
        try:
            self.history = reader.observe_current().history
        finally:
            reader.close()
        self.request = ProjectionOperationCurrentRequest(self.record, "execute", self.grant)

    def permission(self, session):
        return ScopedPermissionGrantService(
            grants=session.scoped_permissions,
            events=session.events,
            transactions=session.transactions,
        )

    def test_native_bundle_matches_existing_ports_and_confirms_supplied_history(self):
        self.arrange_current()
        with self.provider.projection_operation_session(
            self.request, readonly=True, expected_history=self.history
        ) as (_, _, observation):
            facts = observation.read()
            self.assertEqual(facts.identity, self.local_identity)
            self.assertEqual(facts.durable, self.record)
            self.assertEqual(facts.job.id, self.record.job_id)
            self.assertEqual(facts.grant.to_grant(), self.grant)
            self.assertIs(observation.refresh(), facts)
            self.assertFalse(observation.unchanged())
        self.assertTrue(observation.unchanged())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(facts.job, session.runtime.get_job(self.record.job_id))
            self.assertEqual(
                (facts.grant, facts.grant_revision),
                session.scoped_permissions.get_current_with_event_revision(**asdict(self.grant)),
            )
        for mode in ("recover_receipt", "abandon_generation"):
            request = ProjectionOperationCurrentRequest(self.record, mode)
            with self.provider.projection_operation_session(
                request, readonly=True, expected_history=self.history
            ) as (_, _, observation):
                recovery = observation.read()
                self.assertEqual(recovery.durable, facts.durable)
                self.assertEqual(recovery.job, facts.job)
                self.assertIsNone(recovery.grant)
                self.assertIsNone(recovery.grant_revision)
                self.assertIsNone(recovery.abandoned)
            self.assertTrue(observation.unchanged())

    def test_independent_confirmation_detects_committed_grant_revocation(self):
        self.arrange_current()
        committed = False
        # Reserve the writer root first, then commit only after the read snapshot.
        with (
            self.provider.session() as writer,
            self.assertRaises((CoreStorageUnavailable, ProfilePreparationChangesUnavailable)),
            self.provider.projection_operation_session(
                self.request, readonly=True, expected_history=self.history
            ) as (_, _, observation),
        ):
            original = observation.read()
            with writer.transaction() as scope:
                self.permission(writer).revoke_in_current_transaction(
                    **asdict(self.grant), scope=scope, actor_id="fixture"
                )
            committed = True
            self.assertEqual(observation.read(), original)
        self.assertTrue(committed)
        self.assertFalse(observation.unchanged())

    def test_frozen_and_abandoned_operation_match_existing_ports(self):
        self.arrange_current()
        frozen = freeze_operation(self.provider, self.record)
        self.assertIs(frozen.lifecycle_state, RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN)
        self.assertEqual(frozen.inflight_operation, self.record.inflight_operation)
        for mode in ("recover_receipt", "abandon_generation"):
            with self.subTest(mode=mode, abandoned=False):
                request = ProjectionOperationCurrentRequest(frozen, mode)
                with self.provider.projection_operation_session(
                    request, readonly=True, expected_history=self.history
                ) as (_, _, observation):
                    facts = observation.read()
                    self.assertEqual(facts.durable, frozen)
                    self.assertEqual(facts.frozen, frozen)
                    self.assertIsNone(facts.abandoned)
                    self.assertIsNone(facts.grant)
                self.assertTrue(observation.unchanged())
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(facts.frozen, read_source_frozen(session, frozen))
                    self.assertIsNone(session.relevance_projections.read_abandonment(frozen))

        receipt = append_abandonment(self.provider, frozen)
        request = ProjectionOperationCurrentRequest(frozen, "abandon_generation")
        with self.provider.projection_operation_session(
            request, readonly=True, expected_history=self.history
        ) as (_, _, observation):
            abandoned = observation.read()
            self.assertEqual(abandoned.durable, frozen)
            self.assertIsNone(abandoned.frozen)
            self.assertEqual(abandoned.abandoned, receipt)
            self.assertEqual(receipt.payload["previous_effect_outcome"], "outcome_unknown")
        self.assertTrue(observation.unchanged())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(abandoned.durable, session.relevance_projections.get(frozen.job_id))
            self.assertEqual(abandoned.frozen, read_source_frozen(session, frozen))
            self.assertEqual(
                abandoned.abandoned, session.relevance_projections.read_abandonment(frozen)
            )


class SQLiteCurrentOperationTests(
    NativeCurrentContract, fixture.SQLiteVectorFixture, unittest.TestCase
):
    def test_independent_confirmation_detects_committed_grant_revocation(self):
        assert_sqlite_independent_confirmation_after_snapshot_cleanup(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLCurrentOperationTests(NativeCurrentContract, fixture.PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLCurrentOperationTests(
    NativeCurrentContract, fixture.MySQLVectorFixture, unittest.TestCase
):
    def test_native_conditional_payloads_reuse_only_exact_unchanged_heads(self):
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.mysql.database.statements import rows
        from branespace.data_layer.mysql.governance.identity.current import (
            current_identity_query_parts,
            decode_current_identity_records,
        )
        from branespace.data_layer.mysql.governance.permissions.fact_revisions import (
            fact_revision_query_parts,
        )
        from branespace.data_layer.mysql.governance.permissions.scoped import (
            current_grant_query_parts,
            decode_current_grant_records,
        )
        from branespace.data_layer.mysql.relevance.projection_records import (
            current_operation_query_parts,
            decode_current_operation_records,
        )
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        )

        self.arrange_current()

        def read(identity=None, grant=None, *, ordinary=False):
            parts = (
                fact_revision_query_parts(identity=not ordinary, grant=self.grant),
                current_grant_query_parts(self.grant, known_head=grant)
                if ordinary
                else current_operation_query_parts(self.request, known_grant_head=grant),
            )
            if not ordinary:
                parts += (current_identity_query_parts(known_revision=identity),)
            sql, parameters = statement(parts, dialect="mysql", maximum_rows=32)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                return rows(session._connection, sql, parameters)

        def selected(records, prefix):
            return tuple(row for row in records if row["record_role"].startswith(prefix))

        cold = read()
        identity = selected(cold, "retention_identity")[0]["retention_identity_revision"]
        witness = selected(cold, "retention_grant")[0]
        head = (witness["retention_grant_revision"], witness["retention_invalid_revision"])
        self.assertEqual(
            decode_current_identity_records(selected(cold, "identity_")), self.local_identity
        )
        expected = decode_current_operation_records(selected(cold, "operation_"), self.request)
        pair = expected["grant"], expected["grant_revision"]
        self.assertEqual(
            decode_current_grant_records(
                selected(read(ordinary=True), "operation_grant"), self.grant
            ),
            pair,
        )
        warm = read(identity, head)
        self.assertFalse(selected(warm, "identity_"))
        self.assertFalse(selected(warm, "operation_grant"))
        self.assertEqual(
            decode_current_operation_records(
                selected(warm, "operation_"), self.request, retained_grant=pair
            ),
            expected,
        )
        self.assertFalse(selected(read(grant=head, ordinary=True), "operation_grant"))
        with self.assertRaises(ValueError):
            decode_current_operation_records(
                selected(cold, "operation_"), self.request, retained_grant=pair
            )
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                actor_id=None,
                source="fixture.invalid-selector",
                payload={},
            )
        invalidated = read(identity, head)
        self.assertFalse(selected(invalidated, "identity_"))
        self.assertEqual(
            decode_current_grant_records(selected(invalidated, "operation_grant"), self.grant), pair
        )
        with self.provider.session() as session, session.transaction() as scope:
            self.permission(session).revoke_in_current_transaction(
                **asdict(self.grant), scope=scope, actor_id="fixture"
            )
        revoked = read(identity, head)
        current = decode_current_grant_records(selected(revoked, "operation_grant"), self.grant)
        self.assertNotEqual(current, pair)
        self.assertGreater(current[1], pair[1])


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCurrentOperationTests(
    NativeCurrentContract, fixture.IsolatedOracleVectorFixture, unittest.TestCase
):
    def test_exact_native_grant_bind_byte_boundaries_and_lob_discard(self):
        from dataclasses import replace

        from branespace.data_layer.common.relevance.current.components import CurrentComponents
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.oracle.governance.permissions.projection import coordinate_key
        from branespace.data_layer.oracle.relevance.projection_records import GRANT_KEY

        self.arrange_current()
        components = CurrentComponents("oracle")
        sql, base_parameters = statement(
            (components.operation_parts(self.request),), dialect="oracle", maximum_rows=32
        )
        payload = {"schema_version": 1, "fixture": "native-current"}
        # These generic scoped-grant keys exceed this closed port's canonical
        # maintenance key. Exercise its exact adapter SQL without weakening the
        # public selector validation or manufacturing an invalid request.
        for key in ("x" * 4000, "x" * 4001, "é" * 2000, "é" * 2000 + "x"):
            with self.subTest(utf8_bytes=len(key.encode("utf-8")), unicode=key[0] == "é"):
                grant = replace(self.grant, capability_name=key)
                with self.provider.session() as session, session.transaction() as scope:
                    self.permission(session).grant_in_current_transaction(
                        **asdict(grant), authority_scope=payload, scope=scope, actor_id="fixture"
                    )
                parameters = dict(base_parameters)
                parameters["operation_grant_capability_name"] = key
                parameters["operation_projection_key"] = coordinate_key(
                    parameters["operation_grant_" + name] for name in GRANT_KEY
                )
                natives = []
                for _ in range(2):
                    with self.provider.session(readonly=True) as session, session.read_snapshot():
                        natives.append(session._connection.native_for_validation())
                        records = components.read(session._connection, sql, parameters)
                        row = next(
                            row for row in records if row["record_role"] == "operation_grant"
                        )
                        self.assertEqual(row["operation_grant_capability_name"], key)
                        self.assertIsNotNone(row["operation_grant_sequence"])
                        miss = dict(parameters, operation_grant_capability_name=key[:-1] + "z")
                        records = components.read(session._connection, sql, miss)
                        row = next(
                            row for row in records if row["record_role"] == "operation_grant"
                        )
                        self.assertIsNone(row["operation_grant_sequence"])
                    state = self.provider.connection_owner.state()
                    self.assertEqual(state.active, 0)
                    self.assertEqual(state.failed_closures, 0)
                    self.assertEqual(state.idle, int(len(key.encode("utf-8")) <= 4000))
                if len(key.encode("utf-8")) <= 4000:
                    self.assertIs(natives[0], natives[1])
                else:
                    self.assertIsNot(natives[0], natives[1])


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerCurrentOperationTests(
    NativeCurrentContract, fixture.SQLServerVectorFixture, unittest.TestCase
):
    pass


class SQLServerRetainedOwnerTests(SQLServerRestoreFixture):
    def test_actual_owner_reuses_ordinary_and_closed_facts_with_bounded_warm_work(self):
        import json
        from dataclasses import asdict
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        )
        from tests.integration.relevance.performance.native_meter import sqlserver_statement_plan

        self.provider = self.provider()
        self.permission = lambda session: NativeCurrentContract.permission(self, session)
        NativeCurrentContract.arrange_current(self)
        reads = []
        closed_queries = []
        observing_closed = False
        original = FactComponents.read

        # Own-session statistics require no observer login or extra runtime grant.
        # The deltas include fixed before/after observation-query overhead; these
        # diagnostic reads are retained as metadata, not a native-cost gate or
        # whole-workflow SQL measurement.
        def counters(connection):
            values = row(
                connection,
                "SELECT logical_reads,cpu_time FROM sys.dm_exec_sessions WHERE session_id=@@SPID",
            )
            if values is None:
                raise AssertionError("Measured runtime session disappeared.")
            return dict(logical_reads=values["logical_reads"], cpu_ms=values["cpu_time"])

        def measured(components, connection, sql, parameters):
            if observing_closed:
                closed_queries.append((sql, dict(parameters)))
            before = counters(connection)
            result = original(components, connection, sql, parameters)
            after = counters(connection)
            reads.append(
                {
                    "roles": tuple(item["record_role"] for item in result),
                    "logical_reads": after["logical_reads"] - before["logical_reads"],
                    "cpu_ms": after["cpu_ms"] - before["cpu_ms"],
                }
            )
            return result

        def ordinary():
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                return (
                    session.local_identity.read(),
                    session.scoped_permissions.get_current_with_event_revision(
                        **asdict(self.grant)
                    ),
                )

        def closed():
            nonlocal observing_closed
            observing_closed = True
            try:
                with self.provider.projection_operation_session(
                    self.request, readonly=True, expected_history=self.history
                ) as (_, _, observation):
                    facts = observation.read()
            finally:
                observing_closed = False
            self.assertTrue(observation.unchanged())
            return facts

        def payloads(start, prefix):
            return sum(role.startswith(prefix) for item in reads[start:] for role in item["roles"])

        def warm_work():
            start = len(reads)
            ordinary()
            closed()
            self.assertEqual(payloads(start, "identity_"), 0)
            self.assertEqual(payloads(start, "operation_grant"), 0)
            return tuple(
                {key: item[key] for key in ("logical_reads", "cpu_ms")} for item in reads[start:]
            )

        with patch.object(FactComponents, "read", measured):
            identity, pair = ordinary()
            self.assertEqual(identity, self.local_identity)
            self.assertGreater(payloads(0, "identity_"), 0)
            self.assertGreater(payloads(0, "operation_grant"), 0)
            initial_warmup = warm_work()
            small = [warm_work() for _ in range(3)]
            # Valid unrelated canonical grant selectors enlarge precisely the
            # history the cold grant reader would otherwise filter.
            with self.provider.session() as session, session.transaction():
                for index in range(512):
                    payload = asdict(self.grant)
                    payload["risk_class"] = self.grant.risk_class.value
                    payload["capability_name"] = "fixture.unrelated." + str(index)
                    session.events.append(
                        event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                        actor_id=None,
                        source="fixture.unrelated",
                        payload=payload,
                    )
            mutation_warmup = warm_work()
            large = [warm_work() for _ in range(3)]
            nodes = sqlserver_statement_plan(self.operator, closed_queries[-1])
            self.assertTrue(
                any(
                    node.get("table") == "[scoped_grant_fact_state]"
                    and node["operation"] in {"Index Seek", "Clustered Index Seek"}
                    for node in nodes
                )
            )
            print(
                "SQLServer warm retained work "
                + json.dumps(
                    {
                        "unrelated_history_rows": [0, 512],
                        "small": small,
                        "large": large,
                        "warmup": [initial_warmup, mutation_warmup],
                        "closed_plan": nodes,
                    }
                ),
                flush=True,
            )
            # Acquisition count and retained payload suppression remain exact;
            # cold compilation/native bookkeeping is reported separately.
            self.assertEqual(len(small[-1]), len(large[-1]))
            with self.provider.session() as session, session.transaction() as scope:
                self.permission(session).revoke_in_current_transaction(
                    **asdict(self.grant), scope=scope, actor_id="fixture"
                )
            start = len(reads)
            _, revoked = ordinary()
            self.assertNotEqual(revoked, pair)
            self.assertGreater(revoked[1], pair[1])
            self.assertEqual(payloads(start, "identity_"), 0)
            self.assertGreater(payloads(start, "operation_grant"), 0)
            start = len(reads)
            facts = closed()
            self.assertEqual((facts.grant, facts.grant_revision), revoked)
            self.assertEqual(payloads(start, "identity_"), 0)
            self.assertEqual(payloads(start, "operation_grant"), 0)
            with self.provider.session() as session, session.transaction():
                execute(
                    session._connection,
                    "UPDATE branes SET created_at=created_at WHERE id=%(id)s",
                    {"id": self.local_identity.principal_id},
                )
            start = len(reads)
            self.assertEqual(ordinary(), (identity, revoked))
            self.assertGreater(payloads(start, "identity_"), 0)
            self.assertEqual(payloads(start, "operation_grant"), 0)
        self.assertEqual(self.native.connections.state().active, 0)
        self.assertLessEqual(self.native.connections.state().owned, 5)


class OracleFrozenWorkTests(oracle_selected_fixture.OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.provider()
        self.permission = lambda session: NativeCurrentContract.permission(self, session)
        NativeCurrentContract.arrange_current(self)

    def add_frozen(self, start, stop):
        with self.provider.session() as session, session.transaction() as scope:
            store, pending = session.relevance_projections, []
            for index in range(start, stop):
                selected = metadata(1, source_plugin_id="fixture.unrelated.b" + str(index))
                job = session.runtime.create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
                )
                record = store.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=selected
                    ),
                    target_corpus_revision=2,
                    now=NOW,
                )
                record = store.acquire(
                    job_id=job.id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    now=NOW,
                )
                pending.append(
                    ProjectionJournalContract.open_operation(
                        self, store, record, RelevanceHostProjectionOperationKind.APPLY
                    )
                )
            for record in pending:
                store.freeze_after_unknown_provider_effect(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    expected_inflight_operation=record.inflight_operation,
                    terminal_provider_outcome_digest=RECOVERY_DIGEST,
                    now=NOW,
                )

    def add_objects(self, count):
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.provider.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            for _ in range(count):
                brane = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="fixture.unrelated", actor_id=None
                )
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type="fixture.unrelated",
                    participants=(
                        RelationParticipant("left", RelationTargetType.BRANE, brane.id, 1),
                        RelationParticipant(
                            "right", RelationTargetType.BRANE, self.local_identity.principal_id, 2
                        ),
                    ),
                    actor_id=None,
                )

    def test_source_and_storage_probes_do_not_scan_unrelated_frozen_rows_or_objects(self):
        import json
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.relevance.projection_records import (
            current_operation_query_parts,
        )

        components = FactComponents("oracle")
        sql, parameters = statement(
            (current_operation_query_parts(self.request),), dialect="oracle", maximum_rows=32
        )
        reads, stages = [], {}
        original = FactComponents.read
        with self.native.admin() as observer, observer.cursor() as cursor:

            def logical_reads(sid):
                cursor.execute(
                    "SELECT s.value FROM v$sesstat s JOIN v$statname n "
                    "ON n.statistic#=s.statistic# WHERE s.sid=:sid "
                    "AND n.name='session logical reads'",
                    {"sid": sid},
                )
                return cursor.fetchone()[0]

            def measured(component, connection, statement, values):
                sid = int(
                    row(connection, "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual")["sid"]
                )
                before = logical_reads(sid)
                result = original(component, connection, statement, values)
                reads.append(logical_reads(sid) - before)
                return result

            class RollbackProbe(Exception):
                pass

            def source_write():
                with self.provider.session() as session:
                    try:
                        with session.transaction() as scope:
                            selected = metadata(
                                1, source_plugin_id="fixture.writer.probe.r" + uuid4().hex
                            )
                            job = session.runtime.create_job(
                                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                                payload=selected.payload,
                            )
                            sid = int(
                                row(
                                    session._connection,
                                    "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual",
                                )["sid"]
                            )
                            before = logical_reads(sid)
                            session.relevance_projections.create(
                                scope=scope,
                                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                                    job_id=job.id,
                                    metadata=selected,
                                ),
                                target_corpus_revision=2,
                                now=NOW,
                            )
                            used = logical_reads(sid) - before
                            raise RollbackProbe
                    except RollbackProbe:
                        return used

            def sample():
                start = len(reads)
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    records = components.read(session._connection, sql, parameters)
                    self.assertFalse(
                        any(record["record_role"] == "operation_frozen" for record in records)
                    )
                with self.provider.projection_operation_session(
                    self.request, readonly=True, expected_history=self.history
                ) as (_, _, observation):
                    self.assertIsNone(observation.read().frozen)
                self.assertTrue(observation.unchanged())
                measured = reads[start:]
                self.assertEqual(len(measured), 7)
                # Isolated source1; acquisition3; independent confirmation3.
                # Compare total boundary work against the original fixed limit.
                result = [measured[0], sum(measured[1:4]), sum(measured[4:7])]
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    sid = int(
                        row(
                            session._connection,
                            "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual",
                        )["sid"]
                    )
                    for method in ("get_build_for_route", "get_latest_for_route"):
                        before = logical_reads(sid)
                        actual = getattr(session.relevance_projections, method)(
                            self.record.maintenance_route_digest
                        )
                        result.append(logical_reads(sid) - before)
                        self.assertEqual(actual, self.record)
                result.append(source_write())
                return tuple(result)

            def capture(stage):
                for _ in range(3):
                    sample()
                stages[stage] = tuple(sample() for _ in range(3))
                print("Oracle unrelated work " + json.dumps({stage: stages[stage]}), flush=True)

            with patch.object(FactComponents, "read", measured):
                capture("frozen_0")
                self.add_frozen(0, 32)
                capture("frozen_32")
                self.add_frozen(32, 512)
                capture("frozen_512")
                stages["objects_0"] = stages["frozen_512"]
                self.add_objects(32)
                capture("objects_32")
                self.add_objects(480)
                capture("objects_512")
        for family in ("frozen", "objects"):
            initial = stages[family + "_0"]
            final = stages[family + "_512"]
            self.assertTrue(all(len(sample) == 6 for sample in (*initial, *final)))
            for position in range(6):
                with self.subTest(family=family, statement=position):
                    baseline = [sample[position] for sample in initial]
                    self.assertLessEqual(max(baseline) - min(baseline), 32)
                    # Fixed index page maintenance is allowed for the new row;
                    # scanning unrelated source rows is not.
                    allowance = 64 if position == 5 else 32
                    self.assertLessEqual(
                        max(sample[position] for sample in final), max(baseline) + allowance
                    )

    def test_exact_source_hash_virtual_key_and_runtime_protection(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import execute, row

        query = "SELECT projection_source_coordinate(:a,:c,:p) AS source_key FROM dual"
        natives = []
        for _ in range(2):
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                natives.append(session._connection.native_for_validation())
                first = row(session._connection, query, {"a": "ab", "c": "c", "p": "d"})
                second = row(session._connection, query, {"a": "a", "c": "bc", "p": "d"})
                self.assertNotEqual(first, second)
                self.assertEqual(len(first["source_key"]), 32)
                selectors = {
                    name: self.record.authorization.payload[name]
                    for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
                }
                self.assertEqual(
                    session.relevance_projections.get_build_for_source(**selectors), self.record
                )
                self.assertIsNone(
                    session.relevance_projections.get_outcome_unknown_for_source(**selectors)
                )
                self.assertIsNone(
                    row(session._connection, query, {"a": "a", "c": "c", "p": None})["source_key"]
                )
        self.assertIs(natives[0], natives[1])
        for long_value in ("x" * 4001, "é" * 20001):
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(
                    session.relevance_projections.get_latest_for_source(
                        source_plugin_id=self.record.authorization.payload["source_plugin_id"],
                        source_authority_id=long_value,
                        source_corpus_id=self.record.authorization.payload["source_corpus_id"],
                    )
                )
                first = row(
                    session._connection,
                    query,
                    {"a": long_value, "c": "c", "p": "d"},
                    clob_parameters=("a",),
                )
                second = row(
                    session._connection,
                    query,
                    {"a": long_value[:-1] + "z", "c": "c", "p": "d"},
                    clob_parameters=("a",),
                )
                self.assertNotEqual(first, second)
        with self.provider.session() as session, session.transaction():
            before = row(
                session._connection,
                "SELECT source_coordinate_key AS actual,projection_source_coordinate("
                "source_authority_id,source_corpus_id,JSON_VALUE(authorization_json,"
                "'$.source_plugin_id.stringOnly()' RETURNING CLOB)) AS expected "
                "FROM relevance_host_projection_coordination WHERE job_id=:job",
                {"job": self.record.job_id},
            )
            self.assertEqual(before["actual"], before["expected"])
            with self.assertRaises(oracledb.DatabaseError):
                execute(
                    session._connection,
                    "UPDATE relevance_host_projection_coordination SET source_coordinate_key=:key WHERE job_id=:job",
                    {"key": b"0" * 32, "job": self.record.job_id},
                )
            with self.assertRaises(oracledb.DatabaseError):
                execute(
                    session._connection,
                    "UPDATE relevance_host_projection_coordination SET source_corpus_id=source_corpus_id "
                    "WHERE job_id=:job",
                    {"job": self.record.job_id},
                )
            execute(
                session._connection,
                "UPDATE relevance_host_projection_coordination SET updated_at=updated_at WHERE job_id=:job",
                {"job": self.record.job_id},
            )
            self.assertEqual(
                row(
                    session._connection,
                    "SELECT source_coordinate_key AS actual FROM relevance_host_projection_coordination "
                    "WHERE job_id=:job",
                    {"job": self.record.job_id},
                )["actual"],
                before["actual"],
            )

    def test_forward_source_key_backfill_covers_existing_valid_coordination(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
        from branespace.data_layer.oracle.relevance.projections import (
            OracleRelevanceHostProjectionCoordinationStore,
        )
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from tests.support.substrate.oracle_identity import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0026.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            run_forward_migrations(
                connection, require_custody=custody.require_held, migrations=previous
            )
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction() as scope:
                selected = metadata(1)
                job = OracleRuntimeStore(connection, transactions).create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
                )
                OracleRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                ).create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=selected
                    ),
                    target_corpus_revision=2,
                    now=NOW,
                )
            run_forward_migrations(connection, require_custody=custody.require_held)
            stored = row(
                connection,
                "SELECT source_coordinate_key AS actual,projection_source_coordinate("
                "source_authority_id,source_corpus_id,JSON_VALUE(authorization_json,"
                "'$.source_plugin_id.stringOnly()' RETURNING CLOB)) AS expected "
                "FROM relevance_host_projection_coordination WHERE job_id=:job",
                {"job": job.id},
            )
            self.assertEqual(stored["actual"], stored["expected"])
            self.assertEqual(len(stored["actual"]), 32)


class SQLServerFrozenWorkTests(SQLServerRestoreFixture):
    add_frozen = OracleFrozenWorkTests.add_frozen
    add_objects = OracleFrozenWorkTests.add_objects

    def setUp(self):
        super().setUp()
        self.provider = self.provider()
        self.permission = lambda session: NativeCurrentContract.permission(self, session)
        NativeCurrentContract.arrange_current(self)

    def test_source_and_storage_probes_do_not_scan_unrelated_frozen_rows_or_objects(self):
        import json
        from dataclasses import replace
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.relevance.projection_records import (
            current_operation_query_parts,
            decode_current_operation_records,
        )

        # Isolate source/job lookup from canonical grant history. The complete
        # selected acquisition/confirmation still uses the original execute
        # request with its exact fresh maintenance grant.
        journal_request = replace(self.request, mode="recover_receipt", grant=None)
        components = FactComponents("sqlserver")
        sql, parameters = statement(
            (current_operation_query_parts(journal_request),),
            dialect="sqlserver",
            maximum_rows=32,
        )
        reads, stages = [], {}
        original = FactComponents.read

        def measured(component, connection, statement, values):
            query = "SELECT logical_reads FROM sys.dm_exec_sessions WHERE session_id=@@SPID"
            before = row(connection, query)["logical_reads"]
            result = original(component, connection, statement, values)
            reads.append(row(connection, query)["logical_reads"] - before)
            return result

        def sample():
            start = len(reads)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                records = components.read(session._connection, sql, parameters)
                facts = decode_current_operation_records(records, journal_request)
                self.assertIsNone(facts["frozen"])
                self.assertEqual(facts["durable"], self.record)
            with self.provider.projection_operation_session(
                self.request, readonly=True, expected_history=self.history
            ) as (_, _, observation):
                facts = observation.read()
                self.assertIsNone(facts.frozen)
                self.assertEqual(facts.durable, self.record)
            self.assertTrue(observation.unchanged())
            return tuple(reads[start:])

        def capture(stage):
            for _ in range(3):
                sample()
            stages[stage] = tuple(sample() for _ in range(3))
            print("SQLServer unrelated work " + json.dumps({stage: stages[stage]}), flush=True)

        with patch.object(FactComponents, "read", measured):
            capture("frozen_0")
            self.add_frozen(0, 32)
            capture("frozen_32")
            self.add_frozen(32, 512)
            capture("frozen_512")
            stages["objects_0"] = stages["frozen_512"]
            self.add_objects(32)
            capture("objects_32")
            self.add_objects(480)
            capture("objects_512")
        for family in ("frozen", "objects"):
            initial, final = stages[family + "_0"], stages[family + "_512"]
            self.assertTrue(all(len(sample) == 3 for sample in (*initial, *final)))
            for position in range(3):
                with self.subTest(family=family, statement=position):
                    baseline = [sample[position] for sample in initial]
                    self.assertLessEqual(max(baseline) - min(baseline), 32)
                    self.assertLessEqual(
                        max(sample[position] for sample in final), max(baseline) + 32
                    )
        self.assertEqual(self.native.connections.state().active, 0)
