"""Prepare and recheck canonical text context for a managed function-tool Run."""

from __future__ import annotations

import os
import stat
from contextlib import closing

from branespace.app.services.agent_runs.function_tools.turn_facts import require_function_tool_turn
from branespace.app.services.agent_sessions.commands import (
    AgentSessionService,
    _materialize_bounded_conversation_history,
)
from branespace.app.services.agent_sessions.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agent_sessions.turn_context import (
    conversation_context,
    operation_workspace,
    turn_binding,
)
from branespace.data_layer.sqlite.agent_run_delegations.function_tool_turns import (
    function_tool_turn_by_id,
    function_tool_turn_context_events,
)
from branespace.data_layer.sqlite.conversation_agent_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential_session_metadata import (
    sequential_function_tool_context_egress_scope,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    context_selection_event_payload,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError


class FunctionToolTurnContextUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_context_unavailable")


class FunctionToolTurnContextOutcomeUnknown(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_context_outcome_unknown")


def prepare_function_tool_cli_turn(*, profile, computer, claimed, computer_predicates):
    """Construct the request from one canonical turn; never accept supplied history.

    This text-input slice admits no attachment or optional retained role that
    its coordinator cannot yet execute. It creates no initial challenge or Run.
    A selected-context event or workspace is never silently reused on retry.
    """
    return _prepare_function_tool_turn(profile, computer, claimed, computer_predicates)


def prepare_function_tool_web_turn(*, roles, claimed, computer_predicates):
    """Read canonical context only for the exact accepted Web presenter and roles."""
    from branespace.app.services.agent_sessions.function_tool_preparation import (
        PreparedFunctionToolRunRoles,
    )

    if type(roles) is not PreparedFunctionToolRunRoles:
        raise FunctionToolTurnContextUnavailable()
    return _prepare_function_tool_turn(
        roles.profile, roles.computer, claimed, computer_predicates, web_roles=roles
    )


def _prepare_function_tool_turn(profile, computer, claimed, computer_predicates, *, web_roles=None):
    try:
        if web_roles is not None:
            web_roles.require_current()
        with profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(
                lambda: _prepare(
                    profile, computer, claimed, computer_predicates, web_roles=web_roles
                )
            )
    except TransactionOutcomeUnknownError:
        raise FunctionToolTurnContextOutcomeUnknown() from None
    except Exception:
        raise FunctionToolTurnContextUnavailable() from None


def _prepare(profile, computer, claimed, computer_predicates, *, web_roles):
    from branespace.app.services.agent_runs.function_tools.initial_preparation import (
        prepare_function_tool_initial_consent,
        prepare_function_tool_web_initial_consent,
    )
    from branespace.app.services.agent_sessions.function_tool_run_binding import (
        _require_submitted_input,
        require_unbound_function_tool_turn,
    )

    binding = profile.bind_memory_disabled(computer=computer)
    presenter = computer._web_presenter_context_for_operation_approval()
    origin = "local.cli" if web_roles is None else "local.http"
    presenter_id = None if presenter is None else presenter.session.presenter_session_id
    if (
        (presenter is not None) != (web_roles is not None)
        or claimed.command_origin != origin
        or claimed.web_presenter_session_id != presenter_id
        or claimed.attachments
        or profile.record.document.memory_mode.value != "disabled"
        or profile.image_generation is not None
        or profile.web_search is not None
    ):
        raise ValueError
    sessions = AgentSessionService(app_home=profile.home, plugin_source_roots=profile.source_roots)
    with closing(connect_existing_database(database_path(profile.home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction():
            _require_selection(connection, profile, binding, claimed, origin, presenter_id)
            if function_tool_turn_context_events(connection, turn_id=claimed.turn_id):
                raise ValueError
            require_function_tool_context_authority(connection, profile=profile, binding=binding)
            blocks = sessions.read_submitted_text_blocks(
                claimed=claimed, generation_id=claimed.claimed_generation_id
            )
            _require_submitted_input(
                connection, home=profile.home, turn=claimed, text_blocks=blocks
            )
            source, pairs = _history(connection, profile.home, claimed)
            SQLiteEventStore(connection).append(
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=_selection_payload(claimed, source, pairs),
            )
            profile.require_current()
            if web_roles is not None:
                web_roles.require_current()
    workspace = AgentSessionOperationWorkspace.prepare(
        home=profile.home, turn_id=claimed.turn_id, attachments=()
    )
    request = {
        "schema_version": 1,
        "goal": [{"type": "text", "text": block} for block in blocks],
        "metadata": {
            "branespace.conversation_turn.v1": turn_binding(claimed),
            "branespace.conversation_context.v1": conversation_context(source),
            "branespace.operation_workspace.v1": operation_workspace(workspace),
        },
    }
    prepare_consent = (
        prepare_function_tool_initial_consent
        if web_roles is None
        else prepare_function_tool_web_initial_consent
    )
    prepared = prepare_consent(
        profile=profile,
        computer=computer,
        request=request,
        computer_cwd=str(workspace.work),
        computer_predicates=computer_predicates,
        operation_workspace=workspace,
    )
    with (
        closing(connect_existing_database(database_path(profile.home))) as connection,
        SQLiteUnitOfWork(connection).transaction(),
    ):
        if require_unbound_function_tool_turn(connection, consent=prepared) != claimed:
            raise ValueError
    return prepared


def require_function_tool_context_authority(connection, *, profile, binding):
    """The exact tool-aware model and v3 disclosure grants are conjunctive."""
    model = profile.agent.model
    grants = SQLiteScopedPermissionGrantStore(connection)
    for scope in (model.authority_scope, sequential_function_tool_context_egress_scope(binding)):
        record, _ = grants.get_current_with_event_revision(
            caller_plugin_id=binding.payload["agent_provider_plugin_id"],
            capability_name="model.infer",
            risk_class=model.provider.risk_class,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        if (
            record is None
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.authority_scope != scope.payload
        ):
            raise FunctionToolTurnContextUnavailable()


def require_function_tool_turn_context(connection, *, consent, rows):
    turn, profile = rows.turn, consent.profile
    require_function_tool_context_authority(connection, profile=profile, binding=consent.binding)
    if (
        turn.attachments
        or turn.conversation_authority_agent_provider_id
        != consent.binding.payload["agent_provider_id"]
        or turn.conversation_authority_agent_provider_plugin_id
        != consent.binding.payload["agent_provider_plugin_id"]
    ):
        raise ValueError
    events = function_tool_turn_context_events(connection, turn_id=turn.turn_id)
    if len(events) != 1 or events[0] is None:
        raise ValueError
    event = events[0]
    source, pairs = _history(connection, profile.home, turn)
    if (
        event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or event.event_type != AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        or context_selection_event_payload(to_json_compatible(event.payload))
        != _selection_payload(turn, source, pairs)
        or event.sequence <= rows.lifecycle[1].sequence
        or len(rows.lifecycle) > 2
        and event.sequence >= rows.lifecycle[2].sequence
    ):
        raise ValueError
    workspace = consent.operation_workspace
    if (
        type(workspace) is not AgentSessionOperationWorkspace
        or workspace.root != profile.home / "agent-session-workspaces" / turn.turn_id
        or workspace.inputs != workspace.root / "inputs"
        or workspace.work != workspace.root / "work"
        or workspace.outputs != workspace.root / "outputs"
    ):
        raise ValueError
    for path in (workspace.root, workspace.inputs, workspace.work, workspace.outputs):
        metadata = path.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
        ):
            raise ValueError
    if workspace.inspect_output_budget().names or any(workspace.inputs.iterdir()):
        raise ValueError
    plan = consent.prepare_result.plan.payload
    if plan["computer_cwd"] != str(workspace.work) or plan["request"]["metadata"] != {
        "branespace.conversation_turn.v1": turn_binding(turn),
        "branespace.conversation_context.v1": conversation_context(source),
        "branespace.operation_workspace.v1": operation_workspace(workspace),
    }:
        raise ValueError


def _require_selection(connection, profile, binding, claimed, origin, presenter_id):
    rows = function_tool_turn_by_id(connection, turn_id=claimed.turn_id)
    if rows is None or require_function_tool_turn(rows) != claimed:
        raise ValueError
    selection, value = claimed.selection, binding.payload
    if (
        claimed.state is not AgentSessionTurnState.RUNNING
        or claimed.command_origin != origin
        or claimed.web_presenter_session_id != presenter_id
        or len(rows.lifecycle) != 2
        or claimed.execution_profile != profile.record.document.execution_profile
        or (selection.preset_id, selection.preset_revision)
        != (profile.record.preset_id, profile.record.revision)
        or any(
            getattr(selection, name) != value[name]
            for name in (
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        )
        or claimed.conversation_authority_agent_provider_id != value["agent_provider_id"]
        or claimed.conversation_authority_agent_provider_plugin_id
        != value["agent_provider_plugin_id"]
    ):
        raise ValueError


def _history(connection, home, turn):
    candidates = SQLiteAgentSessionTurnStore(connection).completed_before(
        conversation_id=turn.conversation_id,
        accepted_event_sequence=turn.accepted_event_sequence,
        limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    )
    return _materialize_bounded_conversation_history(
        connection, app_home=home, conversation_id=turn.conversation_id, candidates=candidates
    )


def _selection_payload(turn, source, pairs):
    return context_selection_event_payload(
        {
            "turn_id": turn.turn_id,
            "conversation_id": turn.conversation_id,
            "execution_profile": turn.execution_profile,
            "agent_provider_id": turn.conversation_authority_agent_provider_id,
            "agent_provider_plugin_id": turn.conversation_authority_agent_provider_plugin_id,
            "candidate_watermark": turn.accepted_event_sequence,
            "hard_limit_digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            "truncated": source.truncated,
            "selected_pairs": pairs,
        }
    )
