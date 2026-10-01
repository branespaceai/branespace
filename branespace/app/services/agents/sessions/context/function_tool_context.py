"""Prepare and recheck canonical text context for a managed function-tool Run."""

from __future__ import annotations

import base64
import os
import stat
from contextlib import closing

from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
    _regular_file_snapshot,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context,
    operation_workspace,
    turn_binding,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_context_scope,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.history import (
    conversation_history_before,
)
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_by_id,
    function_tool_turn_context_events,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class FunctionToolTurnContextUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_context_unavailable")


class FunctionToolTurnContextOutcomeUnknown(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_turn_context_outcome_unknown")


class FunctionToolTurnContextPermissionRequired(FunctionToolTurnContextUnavailable):
    """An exact model/context grant is absent; no Run has been admitted here."""


class FunctionToolTurnContextStorageBusy(FunctionToolTurnContextUnavailable):
    """An exact host writer admission timeout interrupted context preparation."""


def prepare_function_tool_cli_turn(
    *,
    profile,
    computer,
    claimed,
    computer_predicates,
    memory=None,
    read_requests=(),
    response_construction=None,
):
    """Construct the request from one canonical turn; never accept supplied history.

    Attachments retain their exact accepted artifact identity and private model
    custody. This step creates no initial challenge or Run.
    A selected-context event or workspace is never silently reused on retry.
    """
    return _prepare_function_tool_turn(
        profile,
        computer,
        claimed,
        computer_predicates,
        memory=memory,
        read_requests=read_requests,
        response_construction=response_construction,
    )


def prepare_function_tool_web_turn(
    *, roles, claimed, computer_predicates, read_requests=(), response_construction=None
):
    """Read canonical context only for the exact accepted Web presenter and roles."""
    from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
        PreparedFunctionToolRunRoles,
    )

    if type(roles) is not PreparedFunctionToolRunRoles:
        raise FunctionToolTurnContextUnavailable()
    if roles._surface.remote is not None:
        raise FunctionToolTurnContextUnavailable()
    return _prepare_function_tool_turn(
        roles.profile,
        roles.computer,
        claimed,
        computer_predicates,
        web_roles=roles,
        memory=roles.memory,
        read_requests=read_requests,
        response_construction=response_construction,
    )


def prepare_function_tool_remote_turn(*, roles, claimed, computer_predicates):
    from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
        PreparedFunctionToolRunRoles,
    )
    from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

    if (
        type(roles) is not PreparedFunctionToolRunRoles
        or type(roles._surface.remote) is not _RemoteTurnAuthority
    ):
        raise FunctionToolTurnContextUnavailable()
    return _prepare_function_tool_turn(
        roles.profile,
        roles.computer,
        claimed,
        computer_predicates,
        web_roles=roles,
        memory=roles.memory,
    )


def _prepare_function_tool_turn(
    profile,
    computer,
    claimed,
    computer_predicates,
    *,
    web_roles=None,
    memory=None,
    read_requests=(),
    response_construction=None,
):
    try:
        if web_roles is not None:
            web_roles.require_current()
        with profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(
                lambda: _prepare(
                    profile,
                    computer,
                    claimed,
                    computer_predicates,
                    web_roles=web_roles,
                    memory=memory,
                    read_requests=read_requests,
                    response_construction=response_construction,
                )
            )
    except TransactionOutcomeUnknownError:
        raise FunctionToolTurnContextOutcomeUnknown() from None
    except FunctionToolTurnContextPermissionRequired:
        raise
    except Exception as error:
        raise _context_failure(error) from None


def _context_failure(error):
    """Retain only host exception identities; text never supplies a diagnosis."""
    current, seen, storage_busy = error, set(), False
    for _ in range(8):
        if current is None:
            return (
                FunctionToolTurnContextStorageBusy()
                if storage_busy
                else FunctionToolTurnContextUnavailable()
            )
        if id(current) in seen:
            break
        seen.add(id(current))
        if isinstance(current, TransactionOutcomeUnknownError):
            return FunctionToolTurnContextOutcomeUnknown()
        storage_busy |= type(current) is SQLiteWriterAdmissionTimeout
        current = current.__cause__ or current.__context__
    # A cycle or truncated chain cannot prove a classified pre-Run failure.
    return FunctionToolTurnContextUnavailable()


def _prepare(
    profile,
    computer,
    claimed,
    computer_predicates,
    *,
    web_roles,
    memory,
    read_requests=(),
    response_construction=None,
):
    from branespace.app.services.agents.runs.function_tools.preparation.delegation import (
        materialize_function_tool_read_requests,
    )
    from branespace.app.services.agents.runs.function_tools.preparation.initial import (
        prepare_function_tool_initial_consent,
        prepare_function_tool_remote_initial_consent,
        prepare_function_tool_web_initial_consent,
    )
    from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
        _require_submitted_input,
        require_unbound_function_tool_turn,
    )

    if web_roles is None:
        binding = profile.bind(computer=computer, memory=memory)
    else:
        # Entry checked these exact roles. No callback or transaction separates
        # that check from this binding read; the write below has its own fence.
        if (
            web_roles.profile is not profile
            or web_roles.computer is not computer
            or web_roles.memory is not memory
        ):
            raise ValueError
        binding = web_roles.binding
    presenter = computer._web_presenter_context_for_operation_approval()
    remote = computer._remote_presenter_context_for_operation_approval()
    origin = (
        "remote.channel"
        if remote is not None
        else "local.cli"
        if web_roles is None
        else "local.http"
    )
    actor = "local.node.operator" if remote is None else remote.route.actor_id
    presenter_id = None if presenter is None else presenter.session.presenter_session_id
    if (
        (presenter is not None or remote is not None) != (web_roles is not None)
        or claimed.command_origin != origin
        or claimed.web_presenter_session_id != presenter_id
    ):
        raise ValueError
    sessions = AgentSessionService(app_home=profile.home, plugin_source_roots=profile.source_roots)
    with closing(connect_existing_database(database_path(profile.home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        with runtime_currentness_transaction(transactions):
            if remote is not None and remote.require_in_connection(connection) != claimed:
                raise ValueError
            _require_selection(connection, profile, binding, claimed, origin, presenter_id)
            if function_tool_turn_context_events(connection, turn_id=claimed.turn_id):
                raise ValueError
            require_function_tool_context_authority(
                connection, profile=profile, binding=binding, memory=memory
            )
            blocks = sessions.read_submitted_text_blocks(
                claimed=claimed, generation_id=claimed.claimed_generation_id
            )
            artifact_inputs = (
                ()
                if not claimed.attachments
                else tuple(
                    block
                    for block in sessions.read_submitted_request_blocks(
                        claimed=claimed, generation_id=claimed.claimed_generation_id
                    )
                    if block["type"] == "artifact"
                )
            )
            _require_submitted_input(
                connection,
                home=profile.home,
                turn=claimed,
                text_blocks=blocks,
                actor=actor,
            )
            source, pairs = _history(connection, profile.home, claimed)
            SQLiteEventStore(connection).append(
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=actor,
                payload=_selection_payload(claimed, source, pairs),
            )
            if web_roles is not None:
                # Recheck the presenter and exact binding after the write.
                web_roles.require_current()
            else:
                profile.require_current()
    workspace = AgentSessionOperationWorkspace.prepare(
        home=profile.home, turn_id=claimed.turn_id, attachments=claimed.attachments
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
        prepare_function_tool_remote_initial_consent
        if remote is not None
        else prepare_function_tool_initial_consent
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
        memory=memory,
        artifact_inputs=artifact_inputs,
        function_tool_delegations=materialize_function_tool_read_requests(profile, read_requests),
        response_construction=response_construction,
    )
    try:
        with (
            closing(connect_existing_database(database_path(profile.home))) as connection,
            SQLiteUnitOfWork(connection).transaction(),
        ):
            if require_unbound_function_tool_turn(connection, consent=prepared) != claimed:
                raise ValueError
    except BaseException:
        if prepared.memory_owner is not None:
            prepared.memory_owner.revoke()
        raise
    return prepared


def require_function_tool_context_authority(connection, *, profile, binding, memory=None):
    """The exact tool-aware model and v5 disclosure grants are conjunctive."""
    model = profile.agent.model
    grants = SQLiteScopedPermissionGrantStore(connection)
    for scope in (
        model.authority_scope,
        function_tool_context_scope(binding, memory=memory),
    ):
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
            raise FunctionToolTurnContextPermissionRequired()


def require_function_tool_turn_context(connection, *, consent, rows):
    turn, profile = rows.turn, consent.profile
    require_function_tool_context_authority(
        connection, profile=profile, binding=consent.binding, memory=consent.memory
    )
    if (
        turn.conversation_authority_agent_provider_id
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
        or event.actor_id != consent.prepare_result.plan.payload["actor_id"]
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
    artifacts = (
        ()
        if not turn.attachments
        else tuple(
            block
            for block in AgentSessionService(
                app_home=profile.home, plugin_source_roots=profile.source_roots
            ).read_submitted_request_blocks(claimed=turn, generation_id=turn.claimed_generation_id)
            if block["type"] == "artifact"
        )
    )
    if artifacts != consent.artifact_inputs or workspace.inspect_output_budget().names:
        raise ValueError
    _require_input_files(workspace.inputs, turn.attachments, artifacts)
    plan = consent.prepare_result.plan.payload
    if plan["computer_cwd"] != str(workspace.work) or plan["request"]["metadata"] != {
        "branespace.conversation_turn.v1": turn_binding(turn),
        "branespace.conversation_context.v1": conversation_context(source),
        "branespace.operation_workspace.v1": operation_workspace(workspace),
    }:
        raise ValueError


def _require_input_files(directory, attachments, artifacts):
    """Prove the initial local copies before computer or model custody transfers."""
    expected = {
        f"{attachment.position:02d}-{attachment.display_name}": artifact
        for attachment, artifact in zip(attachments, artifacts, strict=True)
    }
    names = tuple(directory.iterdir())
    if len(names) != len(expected) or {path.name for path in names} != set(expected):
        raise ValueError
    for path in names:
        artifact = expected[path.name]
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            metadata = os.fstat(descriptor)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_nlink != 1
                or metadata.st_uid != os.geteuid()
                or metadata.st_mode & 0o077
                or metadata.st_size != artifact["size_bytes"]
            ):
                raise ValueError
            with os.fdopen(os.dup(descriptor), "rb") as stream:
                content = stream.read(artifact["size_bytes"] + 1)
            if (
                content != base64.b64decode(artifact["data"], validate=True)
                or _regular_file_snapshot(os.fstat(descriptor)) != _regular_file_snapshot(metadata)
                or _regular_file_snapshot(path.lstat()) != _regular_file_snapshot(metadata)
            ):
                raise ValueError
        finally:
            os.close(descriptor)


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
    candidates = conversation_history_before(
        connection,
        conversation_id=turn.conversation_id,
        accepted_event_sequence=turn.accepted_event_sequence,
        limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    )
    return _materialize_bounded_conversation_history(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        objects=LocalObjectStore(root=home / "objects"),
        conversation_id=turn.conversation_id,
        candidates=candidates,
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
            "selected_turns": pairs,
        }
    )
