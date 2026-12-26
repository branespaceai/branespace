"""Event-derived remembered consent survives refresh and revocation fences new admission."""

import io
import json
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.app.services.agents.tools.authority.consent_management import (
    RememberedConsentManagementUnavailable,
    list_remembered_tool_consents,
    revoke_remembered_tool_consent,
)
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    SQLiteRememberedToolApprovalStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_SCHEMA,
    RememberedToolApproval,
    remembered_tool_identity,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.contract.tools.agent.test_binding_authority import model_scope, remote_binding_payload
from tests.contract.tools.agent.test_run_approvals import (
    DIGEST,
    NOW,
    agent_release,
    approval_payload,
)
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider

PROFILE = "preset_" + "a" * 32
OTHER_PROFILE = "preset_" + "b" * 32


class RememberedApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.ToolOperationApprovalStoreTests()
        self.fixture.addCleanup = self.addCleanup
        bindings = SavedToolBindingSet((SavedToolBinding(remote_binding_payload()),))
        with patch.object(
            fixture, "approval_payload", lambda: approval_payload(bindings, origin="local.cli")
        ):
            self.fixture.setUp()
        self.store = self.fixture.store._remembered
        self.conversation = str(uuid4())
        self.bindings = bindings

    def publish(self, scope_name="conversation"):
        f = self.fixture
        approved = f.prepared.transition("approved", expected_revision=1, now=NOW)
        with f.transactions.transaction() as scope:
            f.store.create_prepared(scope=scope, approval=f.prepared)
            f.store.compare_and_set(
                scope=scope, expected=f.prepared, replacement=approved, transitioned_at=NOW
            )
            record = RememberedToolApproval(
                {
                    "schema_id": REMEMBERED_TOOL_APPROVAL_SCHEMA,
                    "schema_version": 1,
                    "consent_id": str(uuid4()),
                    "revision": 1,
                    "state": "active",
                    "scope": scope_name,
                    "profile_id": PROFILE,
                    "conversation_id": self.conversation if scope_name == "conversation" else None,
                    "tool_identity_digest": DIGEST,
                    "source_approval": approved.payload,
                    "tool_name": "remote_update",
                    "source_id": "fixture.mcp",
                    "issued_at": NOW,
                    "updated_at": NOW,
                }
            )
            self.store.publish(scope=scope, record=record)
        return record

    def test_restart_readback_scope_isolation_and_explicit_idempotent_revocation(self):
        record = self.publish()
        f = self.fixture
        fresh = SQLiteRememberedToolApprovalStore(f.connection, transactions=f.transactions)
        self.assertEqual(fresh.get(record.payload["consent_id"]), record)
        selectors = dict(profile_id=PROFILE, conversation_id=self.conversation, identity=DIGEST)
        self.assertEqual(fresh.find_active(**selectors), record)
        self.assertIsNone(fresh.find_active(**{**selectors, "conversation_id": str(uuid4())}))
        self.assertIsNone(fresh.find_active(**{**selectors, "profile_id": OTHER_PROFILE}))
        self.assertIsNone(fresh.find_active(**{**selectors, "identity": "sha256:" + "e" * 64}))
        derived = ToolOperationApproval(
            {
                **record.payload["source_approval"],
                "issued_at": NOW,
                "schema_id": TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
                "remembered_approval_id": record.payload["consent_id"],
                "remembered_approval_revision": 1,
                "remembered_approval_digest": record.digest,
            }
        )
        self.assertEqual(fresh.require_operation(derived, current=True), record)
        # The initialized operator owns no private turn for this storage-only receipt.
        visible = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(f.home), profile_id=PROFILE
        )
        self.assertEqual(visible, {"profile_id": PROFILE, "approvals": [], "next_cursor": None})
        self.assertEqual(fresh.list_for_profile(PROFILE)[0].payload["tool_name"], "remote_update")
        arguments = dict(
            storage_provider=sqlite_storage_provider(f.home),
            profile_id=PROFILE,
            consent_id=record.payload["consent_id"],
            expected_revision=1,
            command_origin="local.cli",
        )
        with self.assertRaises(RememberedConsentManagementUnavailable):
            revoke_remembered_tool_consent(**arguments)
        with f.transactions.transaction() as scope:
            revoked = fresh.revoke(scope=scope, expected=record, now=NOW)
            self.assertEqual(fresh.revoke(scope=scope, expected=revoked, now=NOW), revoked)
        self.assertEqual(revoked.payload["state"], "revoked")
        self.assertIsNone(fresh.find_active(**selectors))
        with self.assertRaises(ValueError):
            fresh.require_operation(derived, current=True)
        self.assertEqual(fresh.require_operation(derived), record)

    def test_profile_choice_matches_other_conversations_but_not_other_profiles(self):
        record = self.publish("profile")
        self.assertEqual(
            self.store.find_active(
                profile_id=PROFILE, conversation_id=str(uuid4()), identity=DIGEST
            ),
            record,
        )
        self.assertIsNone(
            self.store.find_active(
                profile_id=OTHER_PROFILE, conversation_id=self.conversation, identity=DIGEST
            )
        )

    def test_cli_cannot_expose_or_revoke_an_unprovisioned_private_consent(self):
        record = self.publish("profile")
        f = self.fixture
        with closing(connect_existing_database(f.path)) as connection:
            fresh = SQLiteRememberedToolApprovalStore(
                connection, transactions=SQLiteUnitOfWork(connection)
            )
            self.assertEqual(fresh.get(record.payload["consent_id"]), record)
        common = ["--home", str(f.home), "--profile", PROFILE]
        for command in (
            ["list", *common],
            ["revoke", record.payload["consent_id"], "--expected-revision", "1", *common],
            ["list", *common],
        ):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["agent-tools", "remembered-approvals", *command])
            if command[0] == "list":
                self.assertEqual(status, 0, stderr.getvalue())
                self.assertEqual(
                    json.loads(stdout.getvalue()),
                    {"profile_id": PROFILE, "approvals": [], "next_cursor": None},
                )
            else:
                self.assertEqual(status, 1)
                self.assertEqual(stdout.getvalue(), "")
            self.assertNotIn(record.payload["consent_id"], stdout.getvalue() + stderr.getvalue())
        self.assertEqual(self.store.get(record.payload["consent_id"]).payload["state"], "active")

    def test_only_freshness_coordinates_are_excluded_from_identity(self):
        binding = self.bindings.bindings[0]
        agent = {
            **agent_release(),
            "execution_profile": "agent.run.sequential.conversation_function_tools_trusted_host.v1",
        }
        model = model_scope(self.bindings)
        before = remembered_tool_identity(binding, model, agent)
        refreshed = SavedToolBinding(
            {
                **binding.payload,
                "binding_id": str(uuid4()),
                "observed_catalog_revision": binding.payload["observed_catalog_revision"] + 1,
                "tool_options_snapshot_id": str(uuid4()),
            }
        )
        self.assertEqual(remembered_tool_identity(refreshed, model, agent), before)
        changed = SavedToolBinding({**binding.payload, "endpoint_digest": "sha256:" + "e" * 64})
        self.assertNotEqual(remembered_tool_identity(changed, model, agent), before)
        self.assertNotEqual(
            remembered_tool_identity(
                binding, model, {**agent, "agent_runtime_artifact_revision": "sha256:" + "e" * 64}
            ),
            before,
        )
