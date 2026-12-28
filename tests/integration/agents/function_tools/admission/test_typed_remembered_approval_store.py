"""Typed consent retains canonical history and fences revoked authority before reservation."""

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.consent_management import (
    list_remembered_tool_consents,
)
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    SQLiteRememberedToolApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    RememberedToolApproval,
)
from tests.contract.tools.agent.test_binding_authority import remote_binding_payload
from tests.contract.tools.agent.test_remembered_approvals import (
    PROFILE,
    consent_payload,
    derived_approval,
    execution_binding_payload,
)
from tests.contract.tools.agent.test_run_approvals import NOW, approval_payload
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tests.support.substrate.home import sqlite_storage_provider


def execution_approval_payload(bindings):
    leaf = TypedToolExecutionAuthorityScope(bindings.bindings[0])
    return approval_payload(bindings, origin="local.cli") | {
        "leaf_scope_schema_id": leaf.schema_id,
        "leaf_scope_digest": leaf.digest,
    }


class TypedRememberedApprovalStoreTests(unittest.TestCase):
    def configure(self, *, typed=True):
        f = fixture.ToolInvocationJournalTests()
        f.addCleanup = self.addCleanup
        migrations = manager.load_migrations()
        configure = fixture.ToolInvocationJournalTests.configure
        with (
            patch.object(manager, "load_migrations", return_value=migrations),
            patch.object(
                fixture,
                "typed_binding_payload",
                execution_binding_payload if typed else remote_binding_payload,
            ),
            patch.object(
                fixture,
                "approval_payload",
                execution_approval_payload
                if typed
                else lambda bindings: approval_payload(bindings, origin="local.cli"),
            ),
            patch.object(
                fixture.ToolInvocationJournalTests,
                "configure",
                lambda owner: configure(
                    owner, effect="read_only" if typed else "unclassified_external"
                ),
            ),
        ):
            f.setUp()
        return f, migrations

    def first_consent(self, f, *, typed=True):
        approved = f.prepared.transition("approved", expected_revision=1, now=NOW)
        record = RememberedToolApproval(consent_payload(typed=typed, source=approved))
        with f.transactions.transaction() as scope:
            f.store.create_prepared(scope=scope, approval=f.prepared)
            f.store.compare_and_set(
                scope=scope, expected=f.prepared, replacement=approved, transitioned_at=NOW
            )
            f.store._remembered.publish(scope=scope, record=record)
        seal = f.journal.reserve(approval=approved, arguments=fixture.ARGUMENTS)
        f.journal.settle(seal, observation=f.observation(stage="dispatch"))
        return record

    def next_derived(self, f, record):
        f.next_proposal()
        derived = ToolOperationApproval(
            derived_approval(record).payload
            | {
                key: f.prepared.payload[key]
                for key in (
                    "approval_id",
                    "challenge_id",
                    "nonce",
                    "proposal_id",
                    "source_model_move_id",
                    "call_ordinal",
                )
            }
        )
        with f.transactions.transaction() as scope:
            f.store.create_delegated_approved(scope=scope, approval=derived)
        return derived

    def test_revocation_after_derivation_blocks_atomic_reservation_and_keeps_history(self):
        f, _ = self.configure()
        record = self.first_consent(f)
        derived = self.next_derived(f, record)
        with f.transactions.transaction() as scope:
            f.store._remembered.revoke(scope=scope, expected=record, now=NOW)
        before = f.events.list_events()
        moves = f.runtime_store.list_moves_for_run(f.parents["run_id"])
        with self.assertRaises(ToolInvocationPersistenceError):
            f.journal.reserve(approval=derived, arguments=fixture.ARGUMENTS)
        self.assertEqual(f.events.list_events(), before)
        self.assertEqual(f.runtime_store.list_moves_for_run(f.parents["run_id"]), moves)
        self.assertEqual(f.store.get_by_id(derived.payload["approval_id"]), derived)
        self.assertEqual(f.store._remembered.require_operation(derived), record)
        with closing(manager.connect_readonly_database(f.path)) as connection:
            fresh = SQLiteRememberedToolApprovalStore(
                connection, transactions=SQLiteUnitOfWork(connection)
            )
            self.assertEqual(fresh.get(record.payload["consent_id"]).payload["state"], "revoked")
            self.assertEqual(fresh.require_operation(derived), record)
        visible = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(f.home), profile_id=PROFILE
        )
        self.assertEqual(visible, {"profile_id": PROFILE, "approvals": [], "next_cursor": None})
