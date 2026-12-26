"""Canonical session prefix and exact v3 context grants for tool-aware model effects.

Consent and retained-role currentness use explicit fixture seams. This exercises
the real Job/Run/delegation initialization transaction, not public Run admission.
"""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    sequential_agent_run_authority_scope,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.integration.agents.runs.sequential.execution import (
    test_session_initialization as sessions,
)


def initialize_session(*, home, binding, storage_provider, computer=None, now=None):
    initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
    policy, limits = (
        sessions._computer_profile() if computer is None else (computer.policy, computer.limits)
    )
    seed = replace(
        sessions._scope_seed(binding),
        challenge_id=str(uuid4()),
        invocation_id=str(uuid4()),
        execution_profile=binding.payload["execution_profile"],
        issued_at="2026-09-06T11:59:58Z",
        approved_at="2026-09-06T11:59:59Z",
        consumed_at="2026-09-06T12:00:00Z",
        expires_at="2026-09-06T12:10:00Z",
        allowance_total=policy.payload["computer_allowance"],
        predicate_count=policy.payload["predicate_count"],
    )
    if now is not None:

        def stamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        seed = replace(
            seed,
            issued_at=stamp(now - timedelta(seconds=2)),
            approved_at=stamp(now - timedelta(seconds=1)),
            consumed_at=stamp(now),
            expires_at=stamp(now + timedelta(minutes=10)),
        )
    result = _initialize_sequential_agent_session_for_test_fixture(
        app_home=home,
        storage_provider=storage_provider,
        initiator=initiator,
        binding=binding,
        authority_scope=sequential_agent_run_authority_scope(
            initiator=initiator, binding=binding, plan_commitment=seed.plan_commitment
        ),
        delegation_scope_seed=seed,
        computer_policy=policy,
        computer_limits=limits,
    )
    if result.state != "initialized" or result.custody is None:
        raise AssertionError(f"Canonical fixture initialization failed: {result.state}")
    return result.custody.claim_for_worker_launch()


class FunctionToolSessionAuthorityTests(unittest.TestCase):
    def harness(self):
        harness = fixture.FunctionToolModelMoveTests()
        harness.addCleanup = self.addCleanup
        harness.setUp(session_initializer=initialize_session)
        return harness

    def revoke_context(self, harness):
        context = harness.admission.context_egress_scope
        with harness.transactions.transaction():
            revoked = harness.grants.revoke(
                caller_plugin_id=fixture.AGENT_PLUGIN,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=context.schema_id,
                authority_scope_digest=context.digest,
                revoked_by="local.node.operator",
            )
        self.assertIs(revoked.status, ScopedPermissionGrantStatus.REVOKED)

    def test_canonical_session_prefix_supports_actual_model_tool_model_and_reopen(self):
        harness = self.harness()
        self.assertEqual(harness.job.job_type, SEQUENTIAL_AGENT_RUN_JOB_TYPE)
        self.assertEqual(harness.job.job_type, "agent.run.v1")
        self.assertEqual(
            validate_sequential_agent_run_job_metadata(harness.job.payload), harness.job.payload
        )
        self.assertEqual(
            harness.claim.delegation.scope.payload["execution_profile"], harness.profile
        )
        self.assertEqual(
            harness.identity.authority_scope_digest, harness.claim.authority_scope.digest
        )
        harness.test_actual_tool_move_and_private_result_feed_the_next_exact_model()
        with closing(connect_existing_database(database_path(harness.home))) as connection:
            store = SQLiteRuntimeStore(connection)
            self.assertEqual(store.get_job(harness.job.id), harness.job)
            self.assertEqual(store.get_run(harness.run.id), harness.run)
            self.assertEqual(len(store.list_moves_for_run(harness.run.id)), 3)
            self.assertTrue(
                all(
                    move.state is MoveState.COMPLETED
                    for move in store.list_moves_for_run(harness.run.id)
                )
            )
            prefix = SQLiteSequentialRunDelegationStore(connection).get_move_prefix(harness.run.id)
            self.assertEqual(prefix.move_count, 3)
            self.assertEqual(prefix.last_move_id, store.list_moves_for_run(harness.run.id)[-1].id)
            self.assertIs(prefix.last_move_state, MoveState.COMPLETED)

    def test_revoked_context_scope_blocks_first_model_without_consuming_a_move(self):
        harness = self.harness()
        self.revoke_context(harness)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_revoked_context_scope_after_tool_success_prevents_result_disclosure(self):
        harness = self.harness()
        harness.execute_proposed_tool()
        self.revoke_context(harness)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(len(harness.store.list_moves_for_run(harness.run.id)), 2)

    def test_context_revocation_between_materialization_and_handler_dispatch_is_known_no_call(self):
        harness = self.harness()
        release = harness.custody.release_for_model

        def revoke_after_release(*args, **values):
            material = release(*args, **values)
            self.revoke_context(harness)
            return material

        with (
            patch.object(harness.custody, "release_for_model", side_effect=revoke_after_release),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertIs(harness.store.list_moves_for_run(harness.run.id)[0].state, MoveState.FAILED)
        context = harness.admission.context_egress_scope
        grant = harness.grants.get(
            caller_plugin_id=fixture.AGENT_PLUGIN,
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=context.schema_id,
            authority_scope_digest=context.digest,
        )
        self.assertIs(grant.status, ScopedPermissionGrantStatus.REVOKED)
