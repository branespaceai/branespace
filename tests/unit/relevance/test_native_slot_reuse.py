"""Two-slot allocation predicates against real SQL; not proof of native custody."""

import importlib
import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


class NativeSlotReuseTests(unittest.TestCase):
    @contextmanager
    def arrange(self, engine, *, state="invalidated", inflight=None, outcome=None, proof=None):
        module = importlib.import_module(
            f"branespace.data_layer.{engine}.models.native_vector_provisioning"
        )
        prefix = "Oracle" if engine == "oracle" else "PostgreSQL"
        with ExitStack() as stack:
            db = sqlite3.connect(":memory:")
            stack.callback(db.close)
            db.row_factory = sqlite3.Row
            db.executescript(
                "CREATE TABLE relevance_native_vector_slots(scope_digest,slot,origin_job_id);"
                "CREATE TABLE relevance_native_vector_slot_state(scope_digest,slot,current_job_id);"
                "CREATE TABLE relevance_host_projection_coordination(job_id,lifecycle_state,"
                "inflight_operation_id,terminal_provider_outcome,terminal_provider_outcome_digest);"
                "CREATE TABLE relevance_artifact_generations(job_id,published_epoch);"
                "CREATE TABLE relevance_native_binding_retirements(job_id,completion_event_id);"
                "CREATE TABLE relevance_native_vector_steps(job_id,step,completion_event_id);"
            )
            scope, current, private = "sha256:" + "a" * 64, str(uuid4()), str(uuid4())
            for slot, job, lifecycle, epoch in (
                (0, current, "promoted", 2),
                (1, private, state, None),
            ):
                db.execute(
                    "INSERT INTO relevance_native_vector_slots VALUES(?,?,?)", (scope, slot, job)
                )
                db.execute(
                    "INSERT INTO relevance_native_vector_slot_state VALUES(?,?,?)",
                    (scope, slot, job),
                )
                db.execute(
                    "INSERT INTO relevance_host_projection_coordination VALUES(?,?,?,?,?)",
                    (
                        job,
                        lifecycle,
                        inflight if slot else None,
                        outcome if slot else None,
                        proof if slot else None,
                    ),
                )
                db.execute("INSERT INTO relevance_artifact_generations VALUES(?,?)", (job, epoch))
                for step in ("table", "grant", "index"):
                    db.execute(
                        "INSERT INTO relevance_native_vector_steps VALUES(?,?,?)",
                        (job, step, str(uuid4())),
                    )

            def execute(statement, values=()):
                return db.execute(statement.replace("%s", "?").replace(":1", "?"), values)

            connection = SimpleNamespace(execute=execute)
            stack.enter_context(patch.object(module, "binding", return_value=None))
            stack.enter_context(
                patch.object(
                    module,
                    prefix + "VectorArtifacts",
                    return_value=SimpleNamespace(coordinates=lambda _: (scope,)),
                )
            )
            if engine == "oracle":
                stack.enter_context(
                    patch.object(
                        module,
                        "read_rows",
                        side_effect=lambda _, sql, values: execute(sql, values).fetchall(),
                    )
                )
            provisioner = object.__new__(getattr(module, prefix + "NativeVectorLayoutProvisioner"))
            yield SimpleNamespace(
                db=db,
                private=private,
                choose=lambda: provisioner._choose(
                    connection, SimpleNamespace(job_id=str(uuid4()))
                ),
            )

    def test_settled_unpublished_generation_releases_its_slot(self):
        for engine in ("oracle", "postgresql"):
            with self.subTest(engine=engine), self.arrange(engine) as case:
                self.assertEqual(case.choose(), 1)
                # Invalidation between preparation and FINALIZE is safe too.
                case.db.execute(
                    "DELETE FROM relevance_native_vector_steps WHERE job_id=? AND step='index'",
                    (case.private,),
                )
                self.assertEqual(case.choose(), 1)

    def test_exact_no_dispatch_terminal_proof_releases_slot_without_erasing_tombstone(self):
        for engine in ("oracle", "postgresql"):
            with (
                self.subTest(engine=engine),
                self.arrange(
                    engine,
                    inflight=str(uuid4()),
                    outcome="not_committed",
                    proof="sha256:" + "b" * 64,
                ) as case,
            ):
                before = tuple(
                    case.db.execute("SELECT * FROM relevance_host_projection_coordination")
                )
                self.assertEqual(case.choose(), 1)
                self.assertEqual(
                    tuple(case.db.execute("SELECT * FROM relevance_host_projection_coordination")),
                    before,
                )

    def test_current_unfinished_and_unknown_operations_keep_custody(self):
        controls = [
            dict(state=state)
            for state in ("active", "promotion_reserved", "promoted", "outcome_unknown")
        ]
        controls += [
            dict(inflight=str(uuid4())),
            dict(outcome="outcome_unknown", inflight=str(uuid4()), proof="sha256:" + "c" * 64),
            dict(outcome="not_committed", inflight=str(uuid4())),
        ]
        for engine in ("oracle", "postgresql"):
            for control in controls:
                with (
                    self.subTest(engine=engine, control=control),
                    self.arrange(engine, **control) as case,
                    self.assertRaises(NativeVectorLayoutUnavailable),
                ):
                    case.choose()

    def test_missing_preparation_or_unsettled_native_effect_keeps_custody(self):
        for engine in ("oracle", "postgresql"):
            for step in ("table", "grant", "index"):
                for missing in (False, True) if step != "index" else (False,):
                    with (
                        self.subTest(engine=engine, step=step, missing=missing),
                        self.arrange(engine) as case,
                    ):
                        sql = (
                            "DELETE FROM relevance_native_vector_steps"
                            if missing
                            else "UPDATE relevance_native_vector_steps SET completion_event_id=NULL"
                        )
                        case.db.execute(sql + " WHERE job_id=? AND step=?", (case.private, step))
                        with self.assertRaises(NativeVectorLayoutUnavailable):
                            case.choose()

    def test_completed_explicit_retirement_remains_eligible(self):
        for engine in ("oracle", "postgresql"):
            with self.subTest(engine=engine), self.arrange(engine, state="outcome_unknown") as case:
                case.db.execute(
                    "INSERT INTO relevance_native_binding_retirements VALUES(?,?)",
                    (case.private, str(uuid4())),
                )
                self.assertEqual(case.choose(), 1)
