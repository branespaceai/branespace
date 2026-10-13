"""Validated consent values and actual selected graph writers; no worker or Profile admission.

This fixture supplies the already-prepared caller facts at the private binder's
boundary. It does not prove native Profile preparation, tool execution or model I/O.
"""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.message_graph import (
    record_message_graph_in_current_transaction,
    store_text_blocks_content,
)
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _consume_initial_challenge_in_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.lifecycle import (
    _create_zero_move_lifecycle_in_current_transaction,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context,
    operation_workspace,
    turn_binding,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.runtime import function_tool_run_binding as binder
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_context_scope,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    turn_event_payload,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import ModelToolsAuthorityScope
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_values

ACTOR = "local.node.operator"


def arrange(test):
    test.home = ensure_home(test.home).resolve()
    descriptor, request, plan = consent_values.payloads()
    value = function_session_binding()
    value["computer_binding"]["resource_descriptor_revision"] = descriptor.descriptor_revision
    value["computer_binding"]["resource_descriptor_digest"] = descriptor.descriptor_digest
    test.binding = binding = SequentialAgentRunBinding(value)
    for name in (
        "agent_provider_id",
        "model_provider_id",
        "model_id",
        "function_tool_binding_set_digest",
    ):
        request[name] = binding.payload[name]
    for name in tuple(plan):
        if name in binding.payload and name not in {"schema_id", "schema_version"}:
            plan[name] = to_json_compatible(binding.payload[name])
    plan.update(
        agent_binding_digest=binding.digest, computer_binding_digest=binding.computer_binding_digest
    )
    selection = AgentSessionTurnSelection(
        preset_id=plan["saved_profile_id"],
        preset_revision=plan["saved_profile_revision"],
        preset_display_name="Binding proof",
        **{
            key: binding.payload[key]
            for key in (
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        },
    )
    blocks = tuple(block["text"] for block in request["request"]["goal"])
    test.turn = create_turn(test, selection, binding.payload["execution_profile"], blocks)
    workspace = AgentSessionOperationWorkspace.prepare(
        home=test.home, turn_id=test.turn.turn_id, attachments=()
    )
    source = AgentRunConversationHistorySource((), False)
    request["request"]["metadata"] = {
        "branespace.conversation_turn.v1": turn_binding(test.turn),
        "branespace.conversation_context.v1": conversation_context(source),
        "branespace.operation_workspace.v1": operation_workspace(workspace),
    }
    request["computer_cwd"] = str(workspace.work)
    for key in ("request", "computer_cwd"):
        plan[key] = request[key]
    packet = new_sequential_run_challenge_packet(
        challenge_id=plan["challenge_id"],
        safe_computer_resource_descriptor=descriptor,
        prepare_request=SequentialRunPrepareRequest(request),
    )
    prepared = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
    model_scope = ModelToolsAuthorityScope(
        binding.payload["model_authority_scope_schema_id"],
        binding.payload["model_tools_authority_scope"],
    )
    # Synthetic prepared Profile facts. This proof begins after Profile admission.
    profile = SimpleNamespace(
        home=test.home,
        source_roots=(),
        record=SimpleNamespace(preset_id=selection.preset_id, revision=selection.preset_revision),
        agent=SimpleNamespace(
            model=SimpleNamespace(
                authority_scope=model_scope, provider=SimpleNamespace(risk_class=RiskClass.HIGH)
            )
        ),
    )
    test.consent = SimpleNamespace(
        profile=profile,
        binding=binding,
        prepare_result=prepared,
        remote=None,
        memory=None,
        operation_workspace=workspace,
        artifact_inputs=(),
    )
    test.grants = []
    with test.provider.session() as session:
        with session.transaction():
            session.events.append(
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=ACTOR,
                payload=context._selection_payload(test.turn, source, []),
            )
        for grant_scope in (model_scope, function_tool_context_scope(binding)):
            args = dict(
                caller_plugin_id=binding.payload["agent_provider_plugin_id"],
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=grant_scope.schema_id,
                authority_scope_digest=grant_scope.digest,
            )
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).grant(**args, authority_scope=grant_scope.payload, actor_id=ACTOR)
            test.grants.append(args)
        test.history = session.history.current()
    challenge = new_prepared_sequential_run_challenge(
        prepared, physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"]
    )
    issued = plan["issued_at"]
    test.consumed_at = (
        datetime.strptime(issued, "%Y-%m-%dT%H:%M:%SZ") + timedelta(seconds=3)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    with patch.object(persistence, "_transaction_utc_timestamp", return_value=issued):
        persistence.prepare_durable_sequential_run_challenge(
            app_home=test.home, storage_provider=test.provider, challenge=challenge, now=issued
        )
        test.approved = persistence.apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=test.home,
            storage_provider=test.provider,
            expected=challenge,
            prepare_result=prepared,
            approval_phrase=sequential_run_cli_approval_phrase(prepared.plan_commitment),
            transitioned_at=issued,
        ).challenge


def create_turn(test, selection, profile, blocks, *, conversation_id=None, claim=True):
    with test.provider.session() as session, session.transaction() as scope:
        initialize_local_identity_in_session(session, scope=scope)
        test.principal = require_personal_scope(session)
    conversation = conversation_id
    if conversation is None:
        conversation = create_session(
            app_home=test.home,
            storage_provider=test.provider,
            clock=lambda: datetime.now(UTC),
            authority_scope="selected-binding-proof",
            idempotency_key=str(uuid4()),
            actor_id=ACTOR,
            origin="local.cli",
        ).session.session_id
    content = store_text_blocks_content(test.home, blocks)
    with test.provider.session() as session, session.transaction() as scope:
        graph = BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        )
        message = record_message_graph_in_current_transaction(
            registry=graph,
            scope=scope,
            conversation_id=conversation,
            content_object_id=content.object_id.value,
            content_size_bytes=content.size_bytes,
            actor_id=ACTOR,
        )
        turn = graph.create_brane_in_current_transaction(
            scope=scope, brane_type="core.conversation.turn", actor_id=ACTOR
        )
        for kind, members in (
            (
                CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
                (("conversation", conversation), ("turn", turn.id)),
            ),
            (
                CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
                (("turn", turn.id), ("message", message.message_id)),
            ),
        ):
            graph.create_relation_in_current_transaction(
                scope=scope,
                relation_type=kind,
                actor_id=ACTOR,
                participants=tuple(
                    RelationParticipant(
                        role=role,
                        target_type=RelationTargetType.BRANE,
                        target_id=identity,
                        position=index,
                    )
                    for index, (role, identity) in enumerate(members, 1)
                ),
            )
        payload = dict(
            turn_id=turn.id,
            conversation_id=conversation,
            submitted_message_id=message.message_id,
            submitted_content_object_id=content.object_id.value,
            execution_profile=profile,
            **{k: v for k, v in asdict(selection).items() if k != "preset_display_name"},
            conversation_authority_agent_provider_id=selection.agent_provider_id,
            conversation_authority_agent_provider_plugin_id=selection.agent_provider_plugin_id,
            web_presenter_session_id=None,
            attachments=[],
            attachment_egress_confirmed=False,
            command_origin="local.cli",
        )
        event = session.events.append(
            event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            actor_id=ACTOR,
            payload=turn_event_payload(payload),
        )
        queued = session.personal_turns.insert_queued(
            AgentSessionTurnRecord(
                turn_id=turn.id,
                conversation_id=conversation,
                submitted_message_id=message.message_id,
                submitted_content_object_id=content.object_id.value,
                selection=selection,
                state="queued",
                revision=1,
                command_origin="local.cli",
                accepted_event_id=event.id,
                accepted_event_sequence=event.sequence,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
                reason_code="accepted",
                reason="Accepted.",
                created_at=event.created_at,
                updated_at=event.created_at,
                execution_profile=profile,
            ),
            principal_scope=test.principal,
            allowed_profiles=(profile,),
            scope=scope,
        )
        if not claim:
            return queued
        return claim_turn_in_current_transaction(
            turns=session.turns,
            events=session.events,
            record=queued,
            generation_id=str(uuid4()),
            timestamp=event.created_at,
            actor_id=ACTOR,
        )


def consume_and_bind(test, session, scope):
    initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
    binding, approved = test.binding, test.approved
    seed = _delegation_scope_seed_for_consumed_challenge(
        challenge=approved,
        binding=binding,
        consumed_at=test.consumed_at,
        lifetime_seconds=approved.payload["delegation_lifetime_seconds"],
    )
    job, run, delegation = _create_zero_move_lifecycle_in_current_transaction(
        storage=session,
        scope=scope,
        initiator=initiator,
        binding=binding,
        authority_scope=sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=binding,
            plan_commitment=approved.payload["plan_commitment"],
        ),
        seed=seed,
        job_id=str(uuid4()),
        run_id=str(uuid4()),
        delegation_id=str(uuid4()),
    )
    consumed = _consume_initial_challenge_in_transaction(
        scope=scope,
        challenge_store=session.sequential_challenges,
        challenge=approved,
        prepare_result=test.consent.prepare_result,
        delegation=delegation,
        consumed_at=test.consumed_at,
        authority=None,
        storage=session,
        connection=None,
        transactions=None,
    )
    turn = binder.bind_consumed_function_tool_turn(
        storage=session,
        scope=scope,
        consent=test.consent,
        challenge=consumed,
        expected_history=test.history,
    )
    return job, run, consumed, turn
