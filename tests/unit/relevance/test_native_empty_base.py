"""Local predicate/frontier controls; these do not prove native custody or SQL."""

import importlib
import inspect
import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.relevance.vectors.artifact_operations import require_inheritance
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError
from branespace.kernel.ports.relevance.projection_journal import ProjectionOperationState as Journal
from tests.integration.relevance.storage.test_message_vectors import vector_space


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
        if ":1" in statement and isinstance(values, tuple):
            values = {str(index + 1): value for index, value in enumerate(values)}
        return _Cursor(self.db.execute(statement.replace("%s", "?"), values or ()))

    def row(self, statement, values=None):
        with self.execute(statement, values) as cursor:
            return cursor.fetchone()

    def write(self, statement, values=None):
        with self.execute(statement, values) as cursor:
            return cursor.cursor.rowcount


class NativeEmptyBaseTests(unittest.TestCase):
    @contextmanager
    def arrange(self, engine):
        module = importlib.import_module(
            f"branespace.data_layer.{engine}.models.native_vector_provisioning"
        )
        prefix = "Oracle" if engine == "oracle" else "PostgreSQL"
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
        table = module.layout_name(job_id)
        db.executescript(
            "CREATE TABLE dual(marker); INSERT INTO dual VALUES(1);"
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
            module=module,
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
        provisioner = object.__new__(getattr(module, prefix + "NativeVectorLayoutProvisioner"))
        with ExitStack() as patches:
            patches.enter_context(
                patch.object(module, prefix + "VectorArtifacts", return_value=artifacts)
            )
            patches.enter_context(
                patch.object(
                    module,
                    prefix + "RelevanceHostProjectionCoordinationStore",
                    return_value=coordination,
                )
            )
            patches.enter_context(
                patch.object(
                    module,
                    "binding",
                    side_effect=lambda _, identity: state if identity == job_id else case.active,
                )
            )
            if engine == "oracle":
                patches.enter_context(
                    patch.object(
                        module,
                        "read_row",
                        side_effect=lambda _, sql, values=None: connection.row(sql, values),
                    )
                )
                patches.enter_context(
                    patch.object(
                        module,
                        "execute",
                        side_effect=lambda _, sql, values=None: connection.write(sql, values),
                    )
                )
            case.provisioner = provisioner
            yield case

    def catch_up(self, case, *, previous=None):
        # The same control can be loaded externally against the frozen preimage.
        args = [case.connection]
        if "transactions" in inspect.signature(case.provisioner._catch_up).parameters:
            args.append(object())
        args.extend((case.parent, case.selected))
        return case.provisioner._catch_up(*args, previous_job_id=previous)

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

    def test_empty_base_resets_only_lineage_frontier_or_previous_owner(self):
        for engine in ("oracle", "postgresql"):
            for lineage, epoch, previous in (
                ("other", 5, None),
                ("same", 2, None),
                ("same", 3, str(uuid4())),
            ):
                with (
                    self.subTest(engine=engine, lineage=lineage, epoch=epoch, previous=previous),
                    self.arrange(engine) as case,
                ):
                    case.state.update(
                        lineage_id=case.base.job_id if lineage == "same" else str(uuid4()),
                        applied_epoch=epoch,
                    )
                    self.populate(case)
                    self.require_success(case, previous=previous)
                    self.assertEqual(self.count(case), 0)
                    saved = case.connection.row(
                        "SELECT lineage_id,applied_epoch FROM relevance_native_vector_slot_state WHERE slot=1"
                    )
                    self.assertEqual(saved, dict(lineage_id=case.base.job_id, applied_epoch=3))

    def test_repeat_prepare_preserves_all_current_private_rows(self):
        for engine in ("oracle", "postgresql"):
            with self.subTest(engine=engine), self.arrange(engine) as case:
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
        for engine in ("oracle", "postgresql"):
            for previous in (None, str(uuid4())):
                with self.subTest(engine=engine, previous=previous), self.arrange(engine) as case:
                    case.state["applied_epoch"] = 4
                    self.populate(case)
                    self.require_refusal(case, previous=previous)

    def test_known_native_recipe_never_becomes_logical_when_binding_is_missing(self):
        for engine in ("oracle", "postgresql"):
            with self.arrange(engine) as case:
                layout = importlib.import_module(
                    f"branespace.data_layer.{engine}.models.native_vector_layout"
                )
                kinds = [layout.INDEX_KIND]
                if engine == "oracle":
                    kinds.append(layout.IVF_INDEX_KIND)
                for kind in kinds:
                    with self.subTest(engine=engine, kind=kind):
                        case.base_parent.ranking_descriptor.index_kind_id = kind
                        self.require_refusal(case)

    def test_each_contradictory_base_custody_or_logical_member_refuses(self):
        for engine in ("oracle", "postgresql"):
            tables = [
                (name, "job_id")
                for name in (
                    "relevance_vector_members",
                    "relevance_native_vector_layouts",
                    "relevance_native_vector_steps",
                    "relevance_native_vector_bindings",
                    "relevance_native_binding_retirements",
                    "relevance_projection_retirements",
                )
            ] + [
                ("relevance_native_vector_slots", "origin_job_id"),
                ("relevance_native_vector_slot_state", "current_job_id"),
            ]
            for table, column in tables:
                with self.subTest(engine=engine, table=table), self.arrange(engine) as case:
                    case.db.execute(
                        f"INSERT INTO {table}({column}) VALUES(?)", (case.base.job_id,)
                    ).close()
                    self.populate(case)
                    self.require_refusal(case)

    def test_older_independent_native_custody_is_preserved(self):
        for engine in ("oracle", "postgresql"):
            with self.subTest(engine=engine), self.arrange(engine) as case:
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
        for engine in ("oracle", "postgresql"):
            for index, mutate in enumerate(mutations):
                with self.subTest(engine=engine, mutation=index), self.arrange(engine) as case:
                    mutate(case)
                    self.require_refusal(case)

    def test_existing_native_base_still_copies_through_original_binding(self):
        for engine in ("oracle", "postgresql"):
            with self.subTest(engine=engine), self.arrange(engine) as case:
                source = case.module.layout_name(case.base.job_id)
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

    def test_inheritance_keeps_operation_and_target_validation_before_base(self):
        with self.arrange("oracle") as case:
            space = vector_space()
            operation = RelevanceHostProjectionOperation(
                str(uuid4()),
                Kind.SEED,
                1,
                0,
                0,
                "sha256:" + "8" * 64,
                case.base.digest,
                9,
                0,
                8,
                None,
                "2026-10-31T00:00:00.000Z",
            )
            parent = SimpleNamespace(
                job_id=case.parent.job_id,
                lifecycle_state=Lifecycle.ACTIVE,
                inflight_operation=operation,
                base_generation=case.base,
                ranking_descriptor=SimpleNamespace(
                    vector_space_digest=space.digest, dimensions=space.dimensions
                ),
            )
            journal = SimpleNamespace(
                job_id=parent.job_id, operation=operation, state=Journal.RESERVED
            )
            case.base_parent.as_promoted_base_generation.side_effect = AssertionError(
                "base read too soon"
            )
            args = dict(
                parent=parent,
                operation=operation,
                base=case.base,
                vector_space=space,
                publication=None,
                base_parent=case.base_parent,
                base_publication=None,
                journal=journal,
            )
            with self.assertRaisesRegex(ProjectionGenerationError, "Exact published vector base"):
                require_inheritance(**args)
            journal.state = Journal.ABORTED
            with self.assertRaisesRegex(ProjectionGenerationError, "Exact vector operation"):
                require_inheritance(**args)
            case.base_parent.as_promoted_base_generation.assert_not_called()
