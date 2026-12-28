"""PostgreSQL slot frontiers and the common inheritance contract in a local SQL fixture."""

import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.postgresql.models import native_vector_provisioning as provisioning
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


class _Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cursor.close()

    def fetchone(self):
        return self.cursor.fetchone()


class _LocalConnection:
    """Run finite predicates/DML in SQLite, without claiming native behavior."""

    def __init__(self, db):
        self.db, self.statements = db, []

    def execute(self, statement, values=None):
        if not isinstance(statement, str):
            statement = statement.as_string()
        self.statements.append(statement)
        return _Cursor(self.db.execute(statement.replace("%s", "?"), values or ()))

    def row(self, statement, values=None):
        with self.execute(statement, values) as cursor:
            return cursor.fetchone()


class NativeEmptyBaseTests(unittest.TestCase):
    @contextmanager
    def arrange(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = lambda cursor, row: dict(
            zip((d[0] for d in cursor.description), row, strict=True)
        )
        base = RelevanceHostProjectionBaseGeneration(
            str(uuid4()), 3, *["sha256:" + c * 64 for c in "12345"], 8, "sha256:" + "6" * 64
        )
        job_id, scope = str(uuid4()), "sha256:" + "7" * 64
        base_parent = SimpleNamespace(
            lifecycle_state=Lifecycle.PROMOTED,
            ranking_descriptor=SimpleNamespace(index_kind_id="fixture.logical.v1"),
            as_promoted_base_generation=Mock(return_value=base),
        )
        parent = SimpleNamespace(
            job_id=job_id,
            base_generation=base,
            authorization=SimpleNamespace(target_generation=SimpleNamespace(generation=4)),
        )
        generation = dict(
            job_id=base.job_id,
            scope_digest=scope,
            lineage_id=base.job_id,
            epoch=3,
            published_epoch=3,
            member_count=0,
            retired=0,
        )
        target = dict(
            job_id=job_id,
            scope_digest=scope,
            lineage_id=base.job_id,
            epoch=4,
            base_job_id=base.job_id,
        )
        state = dict(lineage_id=base.job_id, applied_epoch=0)
        selected = dict(origin_job_id=job_id, scope_digest=scope, slot=1)
        table = provisioning.layout_name(job_id)
        db.executescript(
            "CREATE TABLE relevance_projection_generations(job_id,base_job_id,"
            "created_operation_id,last_operation_id,state,indexed_through_revision,"
            "inherited_state_materialized,revision);"
            "CREATE TABLE relevance_native_vector_slot_state(scope_digest,slot,current_job_id,"
            "lineage_id,applied_epoch);"
            "CREATE TABLE relevance_native_vector_slots(origin_job_id);"
            + f'CREATE TABLE "{table}"(message_id,artifact_digest);'
        )
        custody = (
            "relevance_vector_members",
            "relevance_native_vector_layouts",
            "relevance_native_vector_steps",
            "relevance_native_vector_bindings",
            "relevance_native_binding_retirements",
            "relevance_projection_retirements",
        )
        for name in custody:
            db.execute(f"CREATE TABLE {name}(job_id)").close()
        operation_id = str(uuid4())
        db.execute(
            "INSERT INTO relevance_projection_generations VALUES(?,?,?,?,?,?,?,?)",
            (base.job_id, None, operation_id, operation_id, "ready", 8, 0, 2),
        ).close()
        db.execute(
            "INSERT INTO relevance_native_vector_slot_state VALUES(?,?,?,?,?)",
            (scope, 1, job_id, base.job_id, 0),
        ).close()
        connection = _LocalConnection(db)
        case = SimpleNamespace(
            db=db,
            connection=connection,
            base=base,
            base_parent=base_parent,
            parent=parent,
            generation=generation,
            target=target,
            state=state,
            selected=selected,
            table=table,
            active=None,
            custody=custody,
        )
        artifacts = SimpleNamespace(
            generation=lambda identity, **_: case.target if identity == job_id else case.generation
        )
        coordination = SimpleNamespace(get=lambda identity: case.base_parent)
        provisioner = object.__new__(provisioning.PostgreSQLNativeVectorLayoutProvisioner)
        with ExitStack() as patches:
            patches.enter_context(
                patch.object(provisioning, "PostgreSQLVectorArtifacts", return_value=artifacts)
            )
            patches.enter_context(
                patch.object(
                    provisioning,
                    "PostgreSQLRelevanceHostProjectionCoordinationStore",
                    return_value=coordination,
                )
            )
            patches.enter_context(
                patch.object(
                    provisioning,
                    "binding",
                    side_effect=lambda _, identity: state if identity == job_id else case.active,
                )
            )
            case.provisioner = provisioner
            yield case

    def catch_up(self, case, *, previous=None):
        return case.provisioner._catch_up(
            case.connection, object(), case.parent, case.selected, previous_job_id=previous
        )

    def populate(self, case, count=2):
        case.db.executemany(
            f'INSERT INTO "{case.table}" VALUES(?,?)',
            ((str(n), "private-artifact-" + str(n)) for n in range(count)),
        ).close()

    def count(self, case):
        return case.connection.row(f'SELECT COUNT(*) AS n FROM "{case.table}"')["n"]

    def require_refusal(self, case, *, previous=None):
        before = self.count(case)
        case.connection.statements.clear()
        with self.assertRaises(NativeVectorLayoutUnavailable):
            self.catch_up(case, previous=previous)
        self.assertFalse(
            any(s.startswith(("DELETE", "INSERT", "UPDATE")) for s in case.connection.statements)
        )
        self.assertEqual(self.count(case), before)

    def require_success(self, case, *, previous=None):
        error = None
        try:
            self.catch_up(case, previous=previous)
        except NativeVectorLayoutUnavailable as exc:
            error = str(exc)
        self.assertIsNone(error, "Published empty logical base was refused: " + str(error))

    def test_repeat_prepare_preserves_all_current_private_rows(self):
        with self.arrange() as case:
            case.state["applied_epoch"] = 3
            self.populate(case, 70)
            self.require_success(case)
            case.db.execute(
                f'INSERT INTO "{case.table}" VALUES(?,?)', ("later", "later-artifact")
            ).close()
            self.require_success(case)
            self.assertEqual(self.count(case), 71)
            self.assertFalse(any(s.startswith("DELETE") for s in case.connection.statements))

    def test_same_lineage_backward_frontier_refuses_before_dml(self):
        for previous in (None, str(uuid4())):
            with self.subTest(previous=previous), self.arrange() as case:
                case.state["applied_epoch"] = 4
                self.populate(case)
                self.require_refusal(case, previous=previous)

    def test_older_independent_native_custody_is_preserved(self):
        with self.arrange() as case:
            older = str(uuid4())
            for table in ("relevance_native_vector_layouts", "relevance_native_vector_steps"):
                case.db.execute(f"INSERT INTO {table} VALUES(?)", (older,)).close()
            self.require_success(case)
            for table in ("relevance_native_vector_layouts", "relevance_native_vector_steps"):
                self.assertEqual(
                    case.connection.row(f"SELECT job_id FROM {table}"), {"job_id": older}
                )

    def test_incomplete_or_mismatched_published_facts_refuse(self):
        mutations = (
            lambda c: setattr(c, "generation", None),
            lambda c: c.generation.update(retired=1),
            lambda c: c.generation.update(published_epoch=None),
            lambda c: c.generation.update(epoch=2, published_epoch=2),
            lambda c: c.generation.update(member_count=1),
            lambda c: c.generation.update(scope_digest="other"),
            lambda c: c.target.update(lineage_id=str(uuid4())),
            lambda c: c.target.update(base_job_id=str(uuid4())),
            lambda c: c.target.update(epoch=3),
            lambda c: setattr(c.base_parent, "lifecycle_state", Lifecycle.INVALIDATED),
            lambda c: c.base_parent.as_promoted_base_generation.configure_mock(
                return_value=replace(c.base, indexed_through_revision=7)
            ),
            lambda c: c.db.execute("DELETE FROM relevance_projection_generations").close(),
            lambda c: c.db.execute(
                "UPDATE relevance_projection_generations SET state='building'"
            ).close(),
            lambda c: c.db.execute(
                "UPDATE relevance_projection_generations SET indexed_through_revision=7"
            ).close(),
            lambda c: c.db.execute(
                "UPDATE relevance_projection_generations SET base_job_id=?", (str(uuid4()),)
            ).close(),
        )
        for index, mutate in enumerate(mutations):
            with self.subTest(mutation=index), self.arrange() as case:
                mutate(case)
                self.require_refusal(case)

    def test_existing_native_base_still_copies_through_original_binding(self):
        with self.arrange() as case:
            source = provisioning.layout_name(case.base.job_id)
            case.db.execute(f'CREATE TABLE "{source}"(message_id,artifact_digest)').close()
            case.db.execute(
                f'INSERT INTO "{source}" VALUES(?,?)', ("base", "base-artifact")
            ).close()
            case.active = dict(
                ready=True,
                current_job_id=case.base.job_id,
                current_revision=1,
                serving_revision=1,
                scope_digest=case.selected["scope_digest"],
                slot=0,
                origin_job_id=case.base.job_id,
            )
            case.state["lineage_id"] = str(uuid4())
            self.populate(case)
            self.require_success(case)
            self.assertEqual(
                case.connection.row(f'SELECT * FROM "{case.table}"'),
                dict(message_id="base", artifact_digest="base-artifact"),
            )
            case.base_parent.as_promoted_base_generation.assert_not_called()
