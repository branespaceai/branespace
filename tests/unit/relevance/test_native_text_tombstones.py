"""Local completion/removal controls; native custody and SQL remain separate gates."""

import sqlite3
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.postgresql.models import native_vector_publication as native
from branespace.data_layer.postgresql.models import projection_generations as generations
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
    ProjectionOperationState,
)


class _Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cursor.close()

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    @property
    def rowcount(self):
        return self.cursor.rowcount


class _LocalConnection:
    """Execute the bounded completion and removal DML locally, not as native proof."""

    def __init__(self, db):
        self.db = db
        self.fail_completion = False

    def execute(self, statement, values=()):
        text = statement if isinstance(statement, str) else statement.as_string()
        if self.fail_completion and text.startswith(
            "INSERT INTO relevance_vector_batch_completions"
        ):
            raise RuntimeError("Synthetic completion acknowledgement failure")
        if "message_id=ANY(%s)" in text:
            (sources,) = values
            text = text.replace(
                "message_id=ANY(%s)", "message_id IN (" + ",".join("?" for _ in sources) + ")"
            )
            values = tuple(sources)
        return _Cursor(self.db.execute(text.replace("%s", "?"), values))


class PostgreSQLNativeTextTombstoneTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = lambda cursor, row: dict(
            zip((item[0] for item in cursor.description), row, strict=True)
        )
        self.connection = _LocalConnection(self.db)
        self.job, self.first, self.second = (str(uuid4()) for _ in range(3))
        self.content = ObjectId("a" * 64)
        self.text_digest, self.image_digest = ("sha256:" + char * 64 for char in "12")
        self.operation = RelevanceHostProjectionOperation(
            str(uuid4()),
            Kind.APPLY,
            1,
            0,
            1,
            "sha256:" + "3" * 64,
            None,
            1,
            1,
            1,
            "sha256:" + "4" * 64,
            "2026-11-07T00:00:00.000Z",
        )
        facets = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            declarations=(
                RelevanceHostProjectionFacetDeclaration("message.text", self.text_digest),
                RelevanceHostProjectionFacetDeclaration(
                    "message.generated_image_1", self.image_digest
                ),
            ),
        )
        self.parent = SimpleNamespace(
            job_id=self.job,
            lifecycle_state=Lifecycle.ACTIVE,
            inflight_operation=self.operation,
            authorization=SimpleNamespace(payload={"source_plugin_id": MESSAGE_SOURCE_PLUGIN_ID}),
            facet_set=facets,
            ranking_descriptor=SimpleNamespace(index_kind_id=native.INDEX_KIND),
        )
        journal = ProjectionOperationRecord(
            self.job,
            self.operation,
            "sha256:" + "5" * 64,
            None,
            ProjectionOperationState.COMPLETED,
            True,
            1,
            b"{}",
        )
        self.table = native.layout_name(self.job)
        self.db.executescript(
            f'CREATE TABLE "{self.table}" (message_id TEXT PRIMARY KEY,artifact_digest TEXT);'
            "CREATE TABLE relevance_native_vector_slot_state(scope_digest TEXT,slot INTEGER,ready BOOLEAN);"
            "CREATE TABLE relevance_vector_batch_completions(job_id TEXT,operation_id TEXT,input_digest TEXT);"
            "CREATE TABLE relevance_vector_facets(facet_digest TEXT,source_plugin_id TEXT,facet_id TEXT);"
            "CREATE TABLE relevance_vector_changes(job_id TEXT,source_id TEXT,facet_digest TEXT,"
            "operation_id TEXT,artifact_digest TEXT);"
            "CREATE TABLE relevance_vector_artifacts(artifact_digest TEXT,version_id TEXT,content_object_id TEXT);"
            "CREATE TABLE relevance_vector_payloads(artifact_digest TEXT);"
            "CREATE TABLE conversation_relevance_messages(message_id TEXT,content_object_id TEXT,eligible BOOLEAN);"
        )
        for index, source in enumerate((self.first, self.second)):
            artifact = "sha256:" + str(index + 6) * 64
            self.db.execute(f'INSERT INTO "{self.table}" VALUES (?,?)', (source, artifact))
            self.db.execute(
                "INSERT INTO relevance_vector_changes VALUES (?,?,?,?,?)",
                (self.job, source, self.text_digest, self.operation.operation_id, artifact),
            )
            self.db.execute(
                "INSERT INTO relevance_vector_artifacts VALUES (?,?,?)",
                (artifact, source, self.content.value),
            )
            self.db.execute("INSERT INTO relevance_vector_payloads VALUES (?)", (artifact,))
            self.db.execute(
                "INSERT INTO conversation_relevance_messages VALUES (?,?,TRUE)",
                (source, self.content.value),
            )
        self.binding = {
            "scope_digest": "sha256:" + "8" * 64,
            "slot": 0,
            "origin_job_id": self.job,
            "ready": False,
        }
        self.db.execute(
            "INSERT INTO relevance_native_vector_slot_state VALUES (?,0,FALSE)",
            (self.binding["scope_digest"],),
        )
        self.db.commit()
        self.scope = object()
        self.transactions = SimpleNamespace(
            require_active_for_connection=Mock(), require_writable=Mock()
        )
        artifacts = SimpleNamespace(
            ensure=Mock(return_value={"published_epoch": None}),
            rows=self.rows,
            execute_many=self.execute_many,
            stage=self.stage,
        )
        self.store = generations.PostgreSQLRelevanceProjectionGenerationStore(
            self.connection,
            self.transactions,
            coordination=SimpleNamespace(get=Mock(return_value=self.parent)),
            journal=SimpleNamespace(get=Mock(return_value=journal)),
            vectors=SimpleNamespace(_artifacts=artifacts),
            require_readable=Mock(),
        )
        # Native admission/slot custody is not simulated as proven here. Keep
        # actual batch validation, source SQL, savepoint and removal DML intact.
        self.enterContext(patch.object(generations, "projection_write", return_value=nullcontext()))
        self.slot = self.enterContext(
            patch.object(native, "lock_private_slot", return_value=self.binding)
        )

    def rows(self, statement, values=()):
        return self.connection.execute(statement, values).fetchall()

    def execute_many(self, statement, values):
        self.db.executemany(statement.replace("%s", "?"), values)

    def stage(self, parent, changes):
        self.db.executemany(
            "INSERT INTO relevance_vector_changes VALUES (?,?,?,?,?)",
            (
                (parent.job_id, source, facet, self.operation.operation_id, artifact)
                for source, facet, artifact in changes
            ),
        )

    def tombstone(self, source, *, text=False):
        return ProjectionSourceTombstone(
            source,
            source,
            "message.text" if text else "message.generated_image_1",
            self.text_digest if text else self.image_digest,
        )

    def complete(self, tombstones, *, positive=()):
        self.store.complete_batch(
            job_id=self.job,
            operation=self.operation,
            message_sources=tuple(
                MessageVectorCandidate(source, self.content) for source in positive
            ),
            record_sources=(),
            tombstones=tombstones,
            scope=self.scope,
        )

    def physical_sources(self):
        return {row["message_id"] for row in self.rows(f'SELECT message_id FROM "{self.table}"')}

    def test_positive_text_survives_same_message_image_tombstone(self):
        self.complete((self.tombstone(self.first),), positive=(self.first,))
        self.assertEqual(self.physical_sources(), {self.first, self.second})
        changes = self.rows(
            "SELECT facet_digest,artifact_digest FROM relevance_vector_changes WHERE source_id=%s",
            (self.first,),
        )
        self.assertEqual(
            {row["facet_digest"] for row in changes}, {self.text_digest, self.image_digest}
        )
        self.assertIsNone(
            next(
                row["artifact_digest"]
                for row in changes
                if row["facet_digest"] == self.image_digest
            )
        )
        self.assertEqual(len(self.rows("SELECT * FROM relevance_vector_batch_completions")), 1)

    def test_text_tombstone_removes_exact_native_source(self):
        self.complete((self.tombstone(self.first, text=True),))
        self.assertEqual(self.physical_sources(), {self.second})
        self.transactions.require_writable.assert_called_once_with(self.connection)
        self.slot.assert_called_once_with(self.connection, self.parent)
        self.assertEqual(len(self.rows("SELECT * FROM relevance_vector_batch_completions")), 1)

    def test_other_message_image_negative_is_not_a_text_removal(self):
        self.complete((self.tombstone(self.first, text=True), self.tombstone(self.second)))
        self.assertEqual(self.physical_sources(), {self.second})
        self.assertEqual(len(self.rows("SELECT * FROM relevance_vector_batch_completions")), 1)

    def test_completion_failure_rolls_back_text_removal(self):
        self.connection.fail_completion = True
        with self.assertRaisesRegex(RuntimeError, "completion acknowledgement"):
            self.complete((self.tombstone(self.first, text=True),))
        self.assertEqual(self.physical_sources(), {self.first, self.second})
        self.assertEqual(self.rows("SELECT * FROM relevance_vector_batch_completions"), [])
        self.assertEqual(
            self.rows("SELECT * FROM relevance_vector_changes WHERE artifact_digest IS NULL"), []
        )

    def test_unsealed_tombstone_facet_refuses_before_native_removal(self):
        forged = ProjectionSourceTombstone(
            self.first, self.first, "message.text", self.image_digest
        )
        with self.assertRaises(ProjectionGenerationError):
            self.complete((forged,))
        self.assertEqual(self.physical_sources(), {self.first, self.second})
        self.slot.assert_not_called()
        self.assertEqual(self.rows("SELECT * FROM relevance_vector_batch_completions"), [])
