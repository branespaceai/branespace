"""Prepare and recheck canonical text context for a managed function-tool Run."""

from __future__ import annotations

import base64
import os
import stat
from contextlib import ExitStack
from dataclasses import replace

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.runtime.storage.managed_history import has_native_phase_reader
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.sessions.context.app_history import (
    function_recipients,
    require_shared,
)
from branespace.app.services.agents.sessions.context.history import (
    materialize_turn_history,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
    _regular_file_snapshot,
)
from branespace.app.services.agents.sessions.context.selection import (
    read_context_selection,
    record_context_selection,
)
from branespace.app.services.agents.sessions.context.selection_owner import (
    prepare_context_selection_owner,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context,
    operation_workspace,
    turn_binding,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
    require_private_turn_in_session,
)
from branespace.app.services.agents.sessions.personal.artifacts import (
    read_private_attachment_blocks,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_context_scope,
)
from branespace.app.services.agents.tools.preparation.storage import (
    require_profile_readiness_after_read,
    runtime_storage_provider,
)
from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    CONVERSATION_HISTORY_SELECTION_DIGEST,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

_SELECTION_TRANSACTION = runtime_currentness_transaction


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
        # Local text selection reads only selected Core state. Its writer checks
        # the exact input and private turn, then revalidates the live roles
        # before it releases any history, creates a workspace, or opens consent.
        owned = (
            web_roles is not None
            and web_roles._surface.remote is None
            and web_roles._observations is not None
            and not claimed.attachments
            and has_native_phase_reader(
                runtime_storage_provider(profile.home, profile.agent.generation)
            )
            and runtime_currentness_transaction is _SELECTION_TRANSACTION
            and all(globals()[name] is method for name, method in _LOCAL_SELECTION)
        )
        if web_roles is not None and not owned:
            observations = web_roles._observations
            if observations is None:
                web_roles.require_current()
            else:

                def require_cancellation(session):
                    rows = session.function_tool_turns.by_id(claimed.turn_id)
                    if rows is None or require_function_tool_turn(rows) != claimed:
                        raise ValueError("function_tool_turn_changed")

                with observations.stage(
                    read_cancellation=require_cancellation,
                    host_only=web_roles._surface.remote is None,
                ) as stage:
                    stage.roles(web_roles)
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
                    owned_input=owned,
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
        if isinstance(current, (TransactionOutcomeUnknownError, TransactionCommittedCleanupError)):
            return FunctionToolTurnContextOutcomeUnknown()
        storage_busy |= type(current) is TransactionAdmissionBusy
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
    owned_input=False,
):
    from branespace.app.services.agents.runs.function_tools.preparation.delegation import (
        materialize_function_tool_read_requests,
    )
    from branespace.app.services.agents.runs.function_tools.preparation.initial import (
        prepare_function_tool_initial_consent,
        prepare_function_tool_remote_initial_consent,
        prepare_function_tool_web_initial_consent,
    )

    selection_owner = prepare_context_selection_owner(
        profile=profile,
        computer=computer,
        memory=memory,
        web_roles=web_roles,
    )
    if web_roles is None:
        binding = (
            profile.bind(computer=computer, memory=memory)
            if selection_owner is None
            else selection_owner.binding
        )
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
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    arguments = dict(
        profile=profile,
        computer=computer,
        provider=provider,
        claimed=claimed,
        binding=binding,
        origin=origin,
        presenter_id=presenter_id,
        memory=memory,
        web_roles=web_roles,
    )
    blocks, artifact_inputs, source = _select_personal_context(
        **arguments,
        actor=actor,
        remote=remote,
        selection_owner=selection_owner,
        owned_input=owned_input,
    )
    workspace = AgentSessionOperationWorkspace.prepare(
        home=profile.home, turn_id=claimed.turn_id, attachments=claimed.attachments
    )
    request = {
        "schema_version": 1,
        "goal": [{"type": "text", "text": block} for block in blocks],
        "metadata": {
            "branespace.conversation_turn.v1": turn_binding(claimed),
            "branespace.conversation_context.v2": conversation_context(source),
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
        _expected_unbound_turn=claimed,
        _conversation_source=source,
    )
    return replace(prepared, conversation_source=source)


def _select_personal_context(
    *,
    profile,
    computer,
    provider,
    claimed,
    binding,
    origin,
    presenter_id,
    memory,
    web_roles,
    actor,
    remote,
    selection_owner=None,
    owned_input=False,
):
    from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
        _require_submitted_input,
        claimed_consent_facts,
    )

    readiness = []
    with ExitStack() as resources:
        if selection_owner is None:
            # Waiting for a callback must not occupy the storage roots needed
            # by the callback's own admission and cleanup.
            resources.enter_context(plugin_runtime_callback_gate())
            if (
                has_native_phase_reader(provider)
                and runtime_currentness_transaction is _SELECTION_TRANSACTION
            ):
                owner = resources.enter_context(
                    provider.phase_session(expected_history=computer._storage_history)
                )
                select = getattr(type(owner), "select_context_selection_window", None)
                if select is not None:
                    select(owner, claimed.conversation_id)
                admission = (
                    web_roles._observations.admission(owner, writer=True)
                    if owned_input
                    else owner.admitted_transaction()
                )
                storage, scope, _ = resources.enter_context(admission)
            else:
                storage = resources.enter_context(provider.session())
                scope = resources.enter_context(runtime_currentness_transaction(storage))
        else:
            storage, scope = resources.enter_context(selection_owner.transaction())
        storage.require_participants(scope)
        storage.history.require_current(computer._storage_history, scope=scope)
        require_shared(
            storage,
            claimed.conversation_id,
            lambda: function_recipients(storage, binding, memory, profile),
        )
        if owned_input:
            observations = web_roles._observations
            resources.enter_context(observations.bind_session(storage))
            observations.require_input_current(storage)
        if remote is not None and remote.require_in_session(storage) != claimed:
            raise ValueError
        facts = (
            claimed_consent_facts(storage, claimed.turn_id, claimed, profile, binding, memory)
            if owned_input
            else NotImplemented
        )
        context_inputs = {} if facts is NotImplemented else {"facts": facts}
        _require_selection(
            None, profile, binding, claimed, origin, presenter_id, storage=storage, **context_inputs
        )
        if storage.function_tool_turns.context_events(claimed.turn_id):
            raise ValueError
        require_function_tool_context_authority(
            None, profile=profile, binding=binding, memory=memory, storage=storage
        )
        blocks = _require_submitted_input(
            None,
            home=profile.home,
            turn=claimed,
            text_blocks=None,
            actor=actor,
            storage=storage,
            **context_inputs,
        )
        artifact_inputs = read_private_attachment_blocks(
            home=profile.home,
            storage=storage,
            principal_scope=require_personal_scope(storage),
            record=claimed,
        )
        observations = None if web_roles is None else web_roles._observations
        source, pairs = _history(
            None, profile.home, claimed, storage=storage, observations=observations
        )
        from branespace.app.services.models.context.sources import ConversationContextOwner

        source = replace(
            source,
            context_owner=ConversationContextOwner(
                provider,
                require_personal_scope(storage),
                claimed,
                claimed.claimed_generation_id,
                profile_record=profile.record,
                reasoning_effort=profile.reasoning_effort,
                prompt_observations=observations,
                history_pin=storage.admitted_history,
            ),
        )
        record_context_selection(
            storage.events,
            transaction_scope=scope,
            actor_id=actor,
            payload=_selection_payload(claimed, source, pairs),
        )
        if web_roles is not None:
            web_roles.require_current(
                _storage_session=storage,
                _transaction_scope=scope,
                _readiness=readiness,
            )
        elif selection_owner is None:
            profile.require_current()
        storage.require_participants(scope)
    if web_roles is not None:
        require_profile_readiness_after_read(profile, readiness)
    return blocks, artifact_inputs, source


def context_grant_selectors(profile, binding, memory):
    model = profile.agent.model
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

    scopes = (model.authority_scope, function_tool_context_scope(binding, memory=memory))
    selectors = tuple(
        ScopedPermissionGrant(
            caller_plugin_id=binding.payload["agent_provider_plugin_id"],
            capability_name="model.infer",
            risk_class=model.provider.risk_class,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        for scope in scopes
    )
    return scopes, selectors


def require_function_tool_context_authority(connection, *, profile, binding, memory=None, storage):
    """The exact tool-aware model and v5 disclosure grants are conjunctive."""
    from branespace.app.services.agents.tools.authority.grants import read_current_grant_set

    grants = storage.scoped_permissions
    scopes, selectors = context_grant_selectors(profile, binding, memory)
    for scope, (record, _) in zip(scopes, read_current_grant_set(grants, selectors), strict=True):
        if (
            record is None
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.authority_scope != scope.payload
        ):
            raise FunctionToolTurnContextPermissionRequired()


def require_function_tool_turn_context(connection, *, consent, rows, storage):
    turn, profile = rows.turn, consent.profile
    require_shared(
        storage,
        turn.conversation_id,
        lambda: function_recipients(storage, consent.binding, consent.memory, profile),
    )
    require_function_tool_context_authority(
        connection, profile=profile, binding=consent.binding, memory=consent.memory, storage=storage
    )
    if (
        turn.conversation_authority_agent_provider_id
        != consent.binding.payload["agent_provider_id"]
        or turn.conversation_authority_agent_provider_plugin_id
        != consent.binding.payload["agent_provider_plugin_id"]
    ):
        raise ValueError
    store = storage.function_tool_turns
    observe = getattr(store, "observed_context_selection", None)
    selection = NotImplemented if observe is None else observe(turn.turn_id, caller_session=storage)
    events = store.context_events(turn.turn_id) if selection is NotImplemented else selection[0]
    if len(events) != 1 or events[0] is None:
        raise ValueError
    event = events[0]
    context_owner = getattr(consent.conversation_source, "context_owner", None)
    observations = getattr(context_owner, "prompt_observations", None)
    source, pairs = _history(
        connection, profile.home, turn, storage=storage, observations=observations
    )
    window = None
    if selection is not NotImplemented and "record" in event.payload:
        current = observe(turn.turn_id, caller_session=storage)
        if current is not NotImplemented and len(current[0]) == 1 and current[0][0] == event:
            window = current[1]
    if (
        event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.actor_id != consent.prepare_result.plan.payload["actor_id"]
        or event.event_type != AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        or (
            read_context_selection(storage.events, event)
            if window is None
            else read_context_selection(storage.events, event, _window=window)
        )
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
    artifacts = read_private_attachment_blocks(
        home=profile.home,
        storage=storage,
        principal_scope=require_personal_scope(storage),
        record=turn,
    )
    if artifacts != consent.artifact_inputs or workspace.inspect_output_budget().names:
        raise ValueError
    _require_input_files(workspace.inputs, turn.attachments, artifacts)
    plan = consent.prepare_result.plan.payload
    if plan["computer_cwd"] != str(workspace.work) or plan["request"]["metadata"] != {
        "branespace.conversation_turn.v1": turn_binding(turn),
        "branespace.conversation_context.v2": conversation_context(source),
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


def _require_selection(
    connection, profile, binding, claimed, origin, presenter_id, *, storage, facts=NotImplemented
):
    from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnConsentFacts

    if facts is NotImplemented:
        rows = storage.function_tool_turns.by_id(claimed.turn_id)
        require_private_turn_in_session(storage, claimed)
    elif type(facts) is FunctionToolTurnConsentFacts and facts.private_turns == (claimed,):
        rows = facts.rows
    else:
        raise ValueError("function_tool_turn_changed")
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


def _history(connection, home, turn, *, storage, observations=None):
    principal = require_personal_scope(storage)

    def read():
        return materialize_turn_history(
            storage, turn, principal, defer_bodies=True, observations=observations
        )

    # The remote-channel caller closes preparation before its consent owner
    # starts. An optional retired cache cannot retire that independent owner;
    # its ordinary reader still validates current history and exit authority.
    if observations is None or observations._closed:
        return read()
    key = (
        "history",
        turn.conversation_id,
        turn.accepted_event_sequence,
        principal,
        turn.execution_profile,
        turn.conversation_authority_agent_provider_id,
        turn.conversation_authority_agent_provider_plugin_id,
    )
    return observations.read_in_session(
        storage,
        key,
        read,
        dependency="history",
        retain=lambda value: len(value[0].messages) <= 4096 and len(value[1]) <= 2048,
        # A peer commit retires reuse. This snapshot still contains the complete selected prefix.
        allow_snapshot_result=True,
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
            "selection_contract_digest": CONVERSATION_HISTORY_SELECTION_DIGEST,
            "truncated": source.truncated,
            "selected_turns": pairs,
        }
    )


_LOCAL_SELECTION = tuple(
    (name, globals()[name])
    for name in (
        "_prepare",
        "prepare_context_selection_owner",
        "_select_personal_context",
        "_require_selection",
        "require_function_tool_context_authority",
        "require_private_turn_in_session",
        "_history",
        "materialize_turn_history",
        "read_private_attachment_blocks",
        "record_context_selection",
    )
)
