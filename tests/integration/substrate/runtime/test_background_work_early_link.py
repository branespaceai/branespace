"""Early sequential dispatch has exact owner identity before Turn settlement."""

from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialInitializationRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationScope,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.runs.sequential.computer.test_operation_sqlite_projection import (
    _agent_binding,
    _binding,
    _limits,
    _policy,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    WEB_PRESENTER_SESSION_ID,
    configured_service,
)


class BackgroundWorkEarlyLinkTests(unittest.TestCase):
    def test_early_dispatch_deduplicates_before_pagination_without_guessing(self):
        with tempfile.TemporaryDirectory() as root:
            service, preset, revision = configured_service(Path(root))
            companion = create_agent_run_composition_preset(
                home=service.app_home,
                display_name="Companion",
                agent_provider_id="agent.example",
                agent_provider_plugin_id="plugin.agent.example",
                model_provider_id="model.example",
                model_provider_plugin_id="plugin.model.example",
                model_id="model.example.default",
                command_origin="local.cli",
                actor_id="local.node.operator",
            ).preset
            preset, revision = companion.preset_id, companion.revision
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Early dispatch test",
                agent_provider_id="agent.example",
                agent_provider_plugin_id="plugin.agent.example",
                model_provider_id="model.example",
                model_provider_plugin_id="plugin.model.example",
                model_id="model.example.default",
                memory_mode="disabled",
                memory_plugin_id=None,
                memory_recall_provider_id=None,
                memory_observe_provider_id=None,
                memory_scope_id=None,
                computer_selection_id=TEST_COMPUTER_SELECTION_ID,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                command_origin="local.cli",
            ).preset
            created = service.create_session(
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="early-session",
            )
            turn = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset,
                preset_revision=revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda _limits: None,
                model_id=None,
                text_blocks=("Fixture request",),
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="early-turn",
            ).turn
            service.claim_next_turn(generation_id=new_worker_generation_id())
            home = service.app_home
            (before,) = read_background_work(
                home, storage_provider=SQLiteConversationStorageProvider(database_path(home))
            ).items
            job_id, run_id = self._early_run(home, turn.turn_id)
            page = read_background_work(
                home,
                storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                limit=1,
            )
            (item,) = page.items
            self.assertEqual(page.total_count, 1)
            self.assertFalse(page.has_more)
            self.assertEqual(item.key, before.key)
            self.assertEqual(
                (item.turn_id, item.job_id, item.run_id), (turn.turn_id, job_id, run_id)
            )
            self.assertEqual((item.owner_state, item.job_state), ("running", "running"))

            with closing(connect_database(database_path(home))) as connection:
                # Missing exact namespace does not merge otherwise plausible work.
                connection.execute(
                    "UPDATE command_idempotency SET profile_namespace='fixture.other' WHERE invocation_id != ''"
                )
            page = read_background_work(
                home, storage_provider=SQLiteConversationStorageProvider(database_path(home))
            )
            self.assertEqual(page.total_count, 2)
            self.assertEqual({item.kind for item in page.items}, {"agent_turn", "job"})

            with closing(connect_database(database_path(home))) as connection:
                connection.execute(
                    "UPDATE command_idempotency SET profile_namespace='agent.run.sequential.trusted_host.v1' "
                    "WHERE profile_namespace='fixture.other'"
                )
                connection.execute(
                    "UPDATE conversation_agent_turns SET state='outcome_unknown', "
                    "terminal_at='2099-01-01T00:00:00.000Z' WHERE turn_id=?",
                    (turn.turn_id,),
                )
            (item,) = read_background_work(
                home, storage_provider=SQLiteConversationStorageProvider(database_path(home))
            ).items
            self.assertEqual((item.owner_state, item.job_state), ("outcome_unknown", "running"))
            self.assertEqual(item.key, before.key)

    def _early_run(self, home, turn_id):
        limits = _limits()
        policy = _policy(limits)
        computer = _binding(
            physical_resource_lock_id="sha256:" + "c" * 64, policy=policy, limits=limits
        )
        binding = _agent_binding(computer_binding=computer)
        job_id, run_id, invocation_id, delegation_id, challenge_id = (
            str(uuid.uuid4()) for _ in range(5)
        )
        authority = f"app_home:{home.resolve()}"
        commitment = "hmac-sha256:" + "a" * 64
        scope = SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": delegation_id,
                "actor_id": "local.node.operator",
                "command_origin": "local.http",
                "authority_scope": authority,
                "challenge_id": challenge_id,
                "invocation_id": invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "execution_profile": binding.payload["execution_profile"],
                "agent_binding_digest": binding.digest,
                "computer_binding_digest": sequential_computer_binding_digest(computer),
                "physical_resource_lock_id": computer["physical_resource_lock_id"],
                "principal_digest": computer["principal_digest"],
                "policy_digest": policy.digest,
                "limits_digest": limits.digest,
                "predicate_count": 1,
                "plan_commitment": commitment,
                "computer_output_flow_id": binding.payload["computer_output_flow_id"],
                "allowance_total": 2,
                "concurrency": 1,
                "issued_at": "2026-07-26T12:00:00Z",
                "approved_at": "2026-07-26T12:00:01Z",
                "consumed_at": "2026-07-26T12:00:02Z",
                "expires_at": "2099-07-26T12:10:02Z",
            }
        )
        delegation = new_active_sequential_run_delegation(scope)
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
        payload = sequential_agent_run_job_metadata(
            invocation_id=invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=sequential_agent_run_authority_scope(
                initiator=initiator, binding=binding, plan_commitment=commitment
            ),
            delegation_id=delegation_id,
            delegation_scope_digest=delegation.delegation_scope_digest,
            plan_commitment=commitment,
        )
        with closing(connect_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=SQLiteSequentialInitializationRuntimeStore(
                    connection, job_id=job_id, run_id=run_id
                ),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as transaction:
                runtime.create_job_in_current_transaction(
                    scope=transaction, job_type="agent.run.v1", payload=payload, actor_id=None
                )
                runtime.transition_job_in_current_transaction(
                    scope=transaction, job_id=job_id, state=JobState.RUNNING, actor_id=None
                )
                runtime.create_run_in_current_transaction(
                    scope=transaction, job_id=job_id, actor_id=None
                )
                runtime.transition_run_in_current_transaction(
                    scope=transaction, run_id=run_id, state=RunState.RUNNING, actor_id=None
                )
                SQLiteSequentialRunDelegationStore(connection, transactions=transactions).create(
                    scope=transaction, delegation=delegation
                )
                SQLiteCommandIdempotencyRegistry(connection).reserve(
                    scope=CommandIdempotencyScope(
                        command_name="kernel.agent_runs.invoke",
                        command_origin="local.http",
                        authority_scope=authority,
                        profile_namespace="agent.run.sequential.trusted_host.v1",
                    ),
                    idempotency_key=f"conversation-turn-{turn_id}",
                    request_digest="sha256:" + "b" * 64,
                    selected_provider_id=None,
                    invocation_id=invocation_id,
                    now="2026-07-26T12:00:02Z",
                    expires_at="2099-07-26T12:10:02Z",
                )
        return job_id, run_id
