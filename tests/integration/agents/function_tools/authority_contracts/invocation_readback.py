"""Authority approval, receipt and invocation readback contracts."""

from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError
from tests.integration.agents.function_tools.admission.test_invocation_history_reuse import (
    ScopedGrantReadbackContract,
)
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class _RollbackFixture(Exception):
    pass


class InvocationReadbackContract(
    ScopedGrantReadbackContract, journal_fixture.SelectedJournalFixture
):
    def test_direct_approval_read_is_one_query_and_custom_readers_keep_dispatch(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.arrange()
        approved = self.approve()
        identity = approved.payload["approval_id"]
        with self.run_storage.write("fixture_direct_approval") as phase:
            store = phase.session.tool_approvals
            meter = PortableDriverCalls(root=REPOSITORY_ROOT)
            with meter.enabled(), meter.measure("approval"):
                self.assertEqual(store.get_by_id(identity), approved)
            self.assertTrue(meter.report()["valid"])
            self.assertEqual(meter.report()["windows"]["approval"]["product"]["execute"], 1)
            self.assertIsNone(store.get_by_id(str(uuid4())))
            for owner, name in ((store, "_lineage"), (store._branes, "get_brane")):
                with (
                    self.subTest(method=name),
                    patch.object(owner, name, wraps=getattr(owner, name)) as reader,
                ):
                    self.assertEqual(store.get_by_id(identity), approved)
                    reader.assert_called_once_with(identity)

    def test_direct_approval_read_rejects_fresh_projection_and_brane_drift(self):
        from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError

        self.arrange()
        approved = self.approve()
        identity = approved.payload["approval_id"]
        wrong_source = self.event_rows()[0].id
        for table, key, field, value in (
            (
                "agent_tool_operation_approvals",
                "approval_id",
                "record_digest",
                "sha256:" + "a" * 64,
            ),
            ("branes", "id", "source_event_id", wrong_source),
        ):
            with (
                self.subTest(table=table),
                self.provider.session() as session,
                self.assertRaises(_RollbackFixture),
                session.transaction(),
            ):
                session._connection.execute(
                    f"UPDATE {table} SET {field}={self.parameter} WHERE {key}={self.parameter}",
                    (value, identity),
                )
                with self.assertRaises(ToolApprovalPersistenceError):
                    session.tool_approvals.get_by_id(identity)
                raise _RollbackFixture
        self.assertEqual(self.approval_row(identity), approved)

    def arrange_retained_runtime(self):
        self.arrange_runtime()

    def reserved_record(self):
        self.arrange()
        self.reserve()
        return self.records()[0]

    def test_journal_readback_is_one_query_and_retains_canonical_validation(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        with self.run_storage.write("fixture_joined_read") as phase:
            meter = PortableDriverCalls(root=REPOSITORY_ROOT)
            with meter.enabled(), meter.measure("journal_readback"):
                observed = phase.session.tool_invocations.get(identity)
            self.assertEqual(observed, expected)
            self.assertIsNot(observed, expected)
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(report["windows"]["journal_readback"]["product"]["execute"], 1)
            self.assertIsNone(phase.session.tool_invocations.get(str(uuid4())))

    def test_receipt_locators_cannot_replace_the_canonical_move_or_approval(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        # Both targets exist, so foreign-key validity cannot hide a selector defect.
        self.next_proposal()
        wrong_move = self.prepared.payload["source_model_move_id"]
        wrong_approval = self.create().payload["approval_id"]
        for role, target in (("tool_move", wrong_move), ("operation_approval", wrong_approval)):
            with (
                self.subTest(role=role),
                self.provider.session() as session,
                self.assertRaises(_RollbackFixture),
                session.transaction(),
            ):
                session._connection.execute(
                    "UPDATE relation_participants SET target_id="
                    + self.parameter
                    + " WHERE relation_id="
                    + self.parameter
                    + " AND role="
                    + self.parameter,
                    (target, identity, role),
                )
                with self.assertRaises(ToolInvocationPersistenceError):
                    session.tool_invocations.get(identity)
                raise _RollbackFixture
        self.assertEqual(self.records()[0], expected)

    def test_missing_or_extra_participants_never_produce_a_partial_receipt(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        for role in ("operation_approval", "tool_move", "source_model_move"):
            with (
                self.subTest(role=role),
                self.provider.session() as session,
                self.assertRaises(_RollbackFixture),
                session.transaction(),
            ):
                session._connection.execute(
                    "DELETE FROM relation_participants WHERE relation_id="
                    + self.parameter
                    + " AND role="
                    + self.parameter,
                    (identity, role),
                )
                with self.assertRaises(ToolInvocationPersistenceError):
                    session.tool_invocations.get(identity)
                raise _RollbackFixture
        self.next_proposal()
        with (
            self.provider.session() as session,
            self.assertRaises(_RollbackFixture),
            session.transaction(),
        ):
            session._connection.execute(
                "INSERT INTO relation_participants (relation_id,position,role,target_type,target_id) "
                "VALUES (" + ",".join([self.parameter] * 5) + ")",
                (identity, 7, "unexpected", "move", self.prepared.payload["source_model_move_id"]),
            )
            with self.assertRaises(ToolInvocationPersistenceError):
                session.tool_invocations.get(identity)
            raise _RollbackFixture

    def test_projection_drift_after_previous_read_is_not_reused(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE moves SET state='completed' WHERE id=" + self.parameter,
                (expected.move.id,),
            )
        with (
            self.run_storage.read("fixture_corrupt_move") as phase,
            self.assertRaises(ToolInvocationPersistenceError),
        ):
            phase.session.tool_invocations.get(identity)

    def test_substituted_approval_reader_keeps_its_original_dispatch(self):
        expected = self.reserved_record()
        with self.run_storage.write("fixture_custom_approval") as phase:
            store = phase.session.tool_invocations
            with patch.object(
                store._approvals, "get_by_id", wraps=store._approvals.get_by_id
            ) as custom:
                self.assertEqual(store.get(expected.reservation.payload["invocation_id"]), expected)
            custom.assert_called_once_with(expected.reservation.approval.payload["approval_id"])
