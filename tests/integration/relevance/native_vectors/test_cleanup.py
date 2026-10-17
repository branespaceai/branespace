"""Operator-only physical retirement preserves canonical uncertainty and source data."""

import importlib
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.integration.relevance.storage.test_projection_journal import RECOVERY_DIGEST
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativeCleanupContract:
    def retired_native(self, *, canonical=True, unresolved_index=False):
        request, vectors = self.populated(count=16)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            coordination_type = type(session.relevance_projections)
        advance = coordination_type.advance_checkpoint
        journal = importlib.import_module(
            self.engine_module + ".models.native_vector_journal"
        ).LayoutJournal
        settle = journal.settle

        def settle_index(owner, step):
            if unresolved_index and step == "index":
                raise RuntimeError("Synthetic unconfirmed finalization")
            return settle(owner, step)

        def lose_finalize(store, **values):
            if values["operation_kind"] is Kind.FINALIZE:
                raise RuntimeError("Synthetic unconfirmed finalization")
            return advance(store, **values)

        with (
            patch.object(coordination_type, "advance_checkpoint", lose_finalize),
            patch.object(journal, "settle", settle_index),
            self.assertRaisesRegex(RuntimeError, "Synthetic unconfirmed finalization"),
        ):
            self.promote_native_fixture(request)
        frozen = ProjectionGenerationContract.freeze(self, request.job_id)
        retirement = ProjectionRetirementRecord(request.job_id, RECOVERY_DIGEST)
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_generations.retire(record=retirement, scope=scope)
            if not canonical:
                return request, retirement, frozen, None, vectors
            event = session.relevance_projections.append_abandonment(
                scope=scope,
                record=frozen,
                failure_id=str(uuid4()),
                failure_revision=1,
                request_digest=retirement.request_digest,
                provider_receipt_digest="sha256:" + "6" * 64,
                provider_runtime_artifact_digest="sha256:" + "7" * 64,
            )
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            if session.runtime.get_job(request.job_id).state is JobState.QUEUED:
                runtime.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=request.job_id,
                    state=JobState.RUNNING,
                    actor_id="kernel.operational.operator",
                )
            runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=request.job_id,
                state=JobState.FAILED,
                actor_id="kernel.operational.operator",
            )
        return request, retirement, frozen, event, vectors

    def test_closed_operator_port_removes_only_retired_native_objects(self):
        request, retirement, frozen, abandonment, vectors = self.retired_native()
        previous = self.steps(request)
        self.assertEqual(len(previous), 3)
        receipt = self.provisioner.retire_message_layout(retirement)
        self.assertEqual(receipt.job_id, request.job_id)
        self.assertEqual(receipt.request_digest, retirement.request_digest)
        self.assertEqual(self.provisioner.retire_message_layout(retirement), receipt)
        retained = self.steps(request)
        self.assertEqual(
            tuple(item for item in retained if item["step"] != "retire"), tuple(previous)
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)
            self.assertEqual(session.relevance_projections.read_abandonment(frozen), abandonment)
            self.assertIsNotNone(
                session.structured_content.read(
                    brane_id=vectors[0].message_id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    object_id=vectors[0].content_object_id,
                    max_bytes=4096,
                )
            )
        self.assertFalse(self.native_manifest()[0]["present"])

    @contextmanager
    def drop_fault(self, *, after=False, refuse=False):
        module = importlib.import_module(self.engine_module + ".models.native_vector_provisioning")
        name = "execute_ddl" if self.engine_module.endswith("postgresql") else "execute"
        execute = getattr(module, name)
        calls = []

        def dispatch(connection, statement, *args, **kwargs):
            text = statement.as_string(connection) if hasattr(statement, "as_string") else statement
            if text.startswith("DROP TABLE "):
                calls.append(text)
                if refuse:
                    raise AssertionError("Cleanup must not replay DROP")
                if after:
                    execute(connection, statement, *args, **kwargs)
                raise RuntimeError("Synthetic lost DROP acknowledgement")
            return execute(connection, statement, *args, **kwargs)

        with patch.object(module, name, dispatch):
            yield calls

    def test_lost_drop_reply_reconciles_without_repeating_ddl(self):
        request, retirement, *_ = self.retired_native()
        with (
            self.drop_fault(after=True) as calls,
            self.assertRaisesRegex(RuntimeError, "Synthetic lost DROP"),
        ):
            self.provisioner.retire_message_layout(retirement)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(
            next(item for item in self.steps(request) if item["step"] == "retire")[
                "completion_event_id"
            ]
        )
        self.assertFalse(self.native_manifest()[0]["present"])
        with self.drop_fault(refuse=True) as calls:
            receipt = self.provisioner.retire_message_layout(retirement)
        self.assertEqual(calls, [])
        self.assertTrue(receipt.completion_event_id)

    def test_unexecuted_drop_intent_is_not_replayed(self):
        request, retirement, *_ = self.retired_native()
        with self.drop_fault(), self.assertRaisesRegex(RuntimeError, "Synthetic lost DROP"):
            self.provisioner.retire_message_layout(retirement)
        with (
            self.drop_fault(refuse=True),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "unresolved"),
        ):
            self.provisioner.retire_message_layout(retirement)
        self.assertTrue(self.native_manifest()[0]["present"])
        self.assertIsNone(
            next(item for item in self.steps(request) if item["step"] == "retire")[
                "completion_event_id"
            ]
        )

    def test_active_and_promoted_generations_cannot_be_cleaned(self):
        request, _vectors = self.populated(count=16)
        retirement = ProjectionRetirementRecord(request.job_id, RECOVERY_DIGEST)
        for promoted in (False, True):
            with self.subTest(promoted=promoted):
                if promoted:
                    self.promote_native_fixture(request)
                previous = self.steps(request)
                with self.drop_fault(refuse=True), self.assertRaises(NativeVectorLayoutUnavailable):
                    self.provisioner.retire_message_layout(retirement)
                self.assertEqual(self.steps(request), previous)
                self.assertTrue(self.native_manifest()[0]["present"])

    def test_logical_provider_receipt_alone_cannot_authorize_ddl(self):
        request, retirement, *_ = self.retired_native(canonical=False)
        previous = self.steps(request)
        with self.drop_fault(refuse=True), self.assertRaises(NativeVectorLayoutUnavailable):
            self.provisioner.retire_message_layout(retirement)
        self.assertEqual(self.steps(request), previous)

    def test_foreign_request_or_history_cannot_retire_native_objects(self):
        request, retirement, *_ = self.retired_native()
        previous = self.steps(request)
        with self.drop_fault(refuse=True), self.assertRaises(NativeVectorLayoutUnavailable):
            self.provisioner.retire_message_layout(
                replace(retirement, request_digest="sha256:" + "a" * 64)
            )
        foreign = replace(
            self.revision, identity=replace(self.revision.identity, store_id=str(uuid4()))
        )
        with (
            patch.object(self.provisioner, "_revision", foreign),
            self.drop_fault(refuse=True),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.retire_message_layout(retirement)
        self.assertEqual(self.steps(request), previous)

    def test_dependent_view_prevents_retirement_without_changing_other_objects(self):
        request, retirement, *_ = self.retired_native()
        previous = self.steps(request)
        self.create_dependent_view(request)
        with (
            self.drop_fault(refuse=True),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "depend"),
        ):
            self.provisioner.retire_message_layout(retirement)
        self.assertEqual(self.steps(request), previous)
        self.assertEqual(self.read_dependent_view(), ())

    def test_unconfirmed_preparation_is_preserved_and_not_retired(self):
        request, retirement, *_ = self.retired_native(unresolved_index=True)
        previous = self.steps(request)
        self.assertIsNone(
            next(item for item in previous if item["step"] == "index")["completion_event_id"]
        )
        with (
            self.drop_fault(refuse=True),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "Uncertain native preparation"),
        ):
            self.provisioner.retire_message_layout(retirement)
        self.assertEqual(self.steps(request), previous)
        self.assertTrue(self.native_manifest()[0]["indexed"])


class PostgreSQLNativeCleanupTests(
    NativeCleanupContract, NativePostgreSQLVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.postgresql"

    def create_dependent_view(self, request):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.models.native_vector_layout import layout_name

        with open_connection(self.owner) as connection:
            connection.execute(
                sql.SQL("CREATE VIEW cleanup_external_view AS SELECT message_id FROM {}").format(
                    sql.Identifier(layout_name(request.job_id))
                )
            )

    def read_dependent_view(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.owner) as connection:
            return tuple(connection.execute("SELECT * FROM cleanup_external_view").fetchall())

    def native_manifest(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.native_catalog import read_native_objects

        with open_connection(self.owner) as connection:
            return read_native_objects(connection)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeCleanupTests(
    NativeCleanupContract, NativeOracleVectorFixture, IsolatedOracleVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.oracle"

    def create_dependent_view(self, request):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.models.native_vector_layout import layout_name

        with open_connection(self.owner) as connection:
            execute(
                connection,
                f'CREATE VIEW cleanup_external_view AS SELECT message_id FROM "{layout_name(request.job_id)}"',
            )

    def read_dependent_view(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows

        with open_connection(self.owner) as connection:
            return rows(connection, "SELECT * FROM cleanup_external_view")

    def native_manifest(self):
        from branespace.data_layer.oracle.database.catalog import read_native_objects
        from branespace.data_layer.oracle.database.connection import open_connection

        with open_connection(self.owner) as connection:
            return read_native_objects(connection)[0]
