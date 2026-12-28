"""PostgreSQL two-slot allocation predicates in a local SQL fixture."""

import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.postgresql.models import native_vector_provisioning as provisioning


class NativeSlotReuseTests(unittest.TestCase):
    @contextmanager
    def arrange(self, *, state="invalidated", inflight=None, outcome=None, proof=None):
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
                return db.execute(statement.replace("%s", "?"), values)

            connection = SimpleNamespace(execute=execute)
            stack.enter_context(patch.object(provisioning, "binding", return_value=None))
            stack.enter_context(
                patch.object(
                    provisioning,
                    "PostgreSQLVectorArtifacts",
                    return_value=SimpleNamespace(coordinates=lambda _: (scope,)),
                )
            )
            provisioner = object.__new__(provisioning.PostgreSQLNativeVectorLayoutProvisioner)
            yield SimpleNamespace(
                db=db,
                private=private,
                choose=lambda: provisioner._choose(
                    connection, SimpleNamespace(job_id=str(uuid4()))
                ),
            )

    def test_exact_no_dispatch_terminal_proof_releases_slot_without_erasing_tombstone(self):
        with self.arrange(
            inflight=str(uuid4()), outcome="not_committed", proof="sha256:" + "b" * 64
        ) as case:
            before = tuple(case.db.execute("SELECT * FROM relevance_host_projection_coordination"))
            self.assertEqual(case.choose(), 1)
            self.assertEqual(
                tuple(case.db.execute("SELECT * FROM relevance_host_projection_coordination")),
                before,
            )
