from __future__ import annotations

from collections.abc import Iterable
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.managed_history import has_native_scoped_reader
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    read_published_scoped_admission,
    runtime_authority_snapshot,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
    AgentRunContractValidationError,
    agent_run_execution_profile_is_contextual,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import PermissionValidationError, RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.commands import CommandPolicy

from .authority_commands import (
    derived_from_prepared,
    read_current_scoped_grants,
    validate_record_scopes,
)
from .bindings import (
    AgentRunBindingError,
    AgentRunHandlerMissingError,
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
    prepare_agent_run_surface_binding,
    revalidate_prepared_agent_run_binding,
)
from .dtos import AgentRunInvocationResult, _all_active
from .lifecycle import AgentRunLifecycle

AGENT_RUN_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_INVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)

AGENT_RUN_DIRECT_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_INVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)

COMMAND_DENIED_REASON = "agent run command denied."

PAYLOAD_INVALID_REASON = "agent run request payload is invalid."

HOME_UNAVAILABLE_REASON = "agent run home is unavailable."

NOT_ROUTED_REASON = "agent run binding is unavailable."

HANDLER_MISSING_REASON = "agent run handler is unavailable."

ADMISSION_DENIED_REASON = "exact agent run authority is required."

INITIALIZATION_UNAVAILABLE_REASON = "agent run lifecycle initialization failed."


@dataclass(frozen=True, slots=True)
class _PreparedAgentRunInvocation:
    app_home: Path
    decision: CommandDecision
    request: AgentRunRequest | AgentRunContextualRequest = field(repr=False)
    binding: PreparedAgentRunBinding = field(repr=False)
    source_roots: tuple[Path, ...]
    vault: SecretVault | None = field(repr=False, compare=False)
    runtime_loading_result: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    execution_profile: str
    _storage_provider: Any = field(repr=False, compare=False, kw_only=True)

    @property
    def selected_agent_provider_id(self):
        return self.binding.agent_provider_id


class AgentRunAuthorityUnavailable(RuntimeError):
    """Raised when either exact scoped grant cannot be proven active."""


def _prepare_agent_run_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str | None,
    direct_operator: bool,
    direct_http_authorized: bool,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    runtime_loading_result: PluginRuntimeLoadingResult | None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    storage_provider=None,
    native_stats_repository=None,
) -> _PreparedAgentRunInvocation | AgentRunInvocationResult:
    command_policy = (
        AGENT_RUN_DIRECT_COMMAND_POLICY
        if direct_operator and direct_http_authorized
        else AGENT_RUN_COMMAND_POLICY
    )
    try:
        decision = command_policy.decide(
            CommandRequest(command_name=AGENT_RUN_INVOKE_COMMAND, origin=command_origin)
        )
    except CommandValidationError:
        decision = CommandDecision(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            origin=(
                command_origin
                if isinstance(command_origin, str)
                and command_origin
                and command_origin == command_origin.strip()
                else "invalid"
            ),
            allowed=False,
            reason=COMMAND_DENIED_REASON,
        )
    if not decision.allowed:
        return invocation_result(
            app_home=None,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="command_denied",
            reason=decision.reason,
        )

    try:
        request = (
            AgentRunContextualRequest.from_payload(request_payload)
            if agent_run_execution_profile_is_contextual(execution_profile)
            else AgentRunRequest.from_payload(request_payload)
        )
    except AgentRunContractValidationError:
        return invocation_result(
            app_home=None,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="payload_invalid",
            reason=PAYLOAD_INVALID_REASON,
        )

    source_roots = tuple(Path(root) for root in plugin_source_roots)
    app_home = resolve_home(home)
    with ExitStack() as owners:
        try:
            runtime = runtime_loading_result
            if runtime is None:
                runtime = owners.enter_context(
                    load_plugin_runtime_providers(
                        home=app_home,
                        plugin_source_roots=source_roots,
                        storage_provider=storage_provider,
                        native_stats_repository=native_stats_repository,
                    )
                )
            if storage_provider is None and runtime._publication_metadata is not None:
                storage_provider = runtime._publication_metadata.storage_provider
            if direct_operator:
                prepared = prepare_agent_run_surface_binding(
                    runtime_snapshot=runtime,
                    command_origin=decision.origin,
                    agent_provider_id=agent_provider_id,
                    model_provider_id=model_provider_id,
                    model_id=model_id,
                    execution_profile=execution_profile,
                )
            else:
                assert caller_plugin_id is not None
                prepared = prepare_agent_run_binding(
                    runtime_snapshot=runtime,
                    caller_plugin_id=caller_plugin_id,
                    agent_provider_id=agent_provider_id,
                    model_provider_id=model_provider_id,
                    model_id=model_id,
                    execution_profile=execution_profile,
                )
        except AgentRunHandlerMissingError:
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="handler_missing",
                reason=HANDLER_MISSING_REASON,
            )
        except AgentRunBindingError, OSError, RuntimeError, ValueError:
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="not_routed",
                reason=NOT_ROUTED_REASON,
            )

        from .model_authority import (
            AUTHORITY_SERVICE_UNAVAILABLE_REASON,
            AgentRunModelAuthorityRejected,
            AgentRunModelAuthorityUnavailable,
        )

        try:
            require_initial_grants(
                home=app_home, runtime=runtime, prepared=prepared, storage_provider=storage_provider
            )
        except (
            AgentRunAuthorityUnavailable,
            AgentRunModelAuthorityRejected,
            PermissionGrantReadError,
        ):
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="admission_denied",
                reason=ADMISSION_DENIED_REASON,
            )
        except AgentRunModelAuthorityUnavailable:
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="unavailable",
                reason=AUTHORITY_SERVICE_UNAVAILABLE_REASON,
            )

        result = _PreparedAgentRunInvocation(
            app_home=app_home,
            decision=decision,
            request=request,
            binding=prepared,
            source_roots=source_roots,
            vault=vault,
            runtime_loading_result=runtime,
            requested_agent_provider_id=agent_provider_id,
            requested_model_provider_id=model_provider_id,
            selected_model_id=model_id,
            execution_profile=execution_profile,
            _storage_provider=storage_provider,
        )
        owners.pop_all()
        return result


def read_initialized_run(preparation, locator):
    if not current_http_preparation(preparation):
        return NotImplemented
    prepared, runtime = preparation.binding, preparation.runtime_loading_result
    try:
        binding = revalidate_prepared_agent_run_binding(runtime_snapshot=runtime, prepared=prepared)
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return NotImplemented
    try:
        combined = read_published_scoped_admission(
            preparation.app_home,
            storage_provider=preparation._storage_provider,
            runtime_loading_result=runtime,
            selectors=exact_agent_run_grant_selectors(binding),
            run_locator=locator,
        )
    except PermissionGrantReadError, ScopedPermissionGrantReadError:
        # Reacquire through the ordinary readers to distinguish a broken Run
        # from an unavailable grant. No provider has been entered.
        return NotImplemented
    if combined is NotImplemented:
        return NotImplemented
    authority, run = combined
    try:
        require_exact_agent_run_grant_records(
            binding, tuple(fact.record for fact in authority.scoped_grants)
        )
    except AgentRunAuthorityUnavailable:
        binding = None
    return run, binding


def revalidate_agent_run_operation(
    *,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
    storage_session,
) -> PreparedAgentRunBinding | None:
    try:
        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_loading_result,
            prepared=prepared,
        )
        _require_exact_agent_run_grants_in_session(storage_session, current)
    except AgentRunBindingError, AgentRunAuthorityUnavailable, OSError, RuntimeError, ValueError:
        return None
    return current


def revalidate_agent_run_child_authority(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
    storage_provider=None,
    storage_session=None,
    preparation_read=None,
) -> tuple[str, PreparedAgentRunBinding | None]:
    try:
        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_loading_result,
            prepared=prepared,
        )
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return "unavailable", None
    try:
        require_exact_agent_run_grants(
            app_home=app_home,
            prepared=current,
            runtime_loading_result=runtime_loading_result,
            storage_provider=storage_provider,
            storage_session=storage_session,
            preparation_read=preparation_read,
        )
    except AgentRunAuthorityUnavailable:
        return "authority_denied", None
    return "succeeded", current


def require_exact_agent_run_grants(
    *,
    app_home: Path,
    runtime_loading_result: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
    storage_provider=None,
    storage_session=None,
    preparation_read=None,
) -> None:
    try:
        if preparation_read is not None:
            from branespace.app.services.models.inference.authority_queries import (
                ModelAdmissionRead,
            )

            if type(preparation_read) is not ModelAdmissionRead or storage_session is not None:
                raise PermissionGrantReadError("Bound model preparation changed its read owner.")
            records = preparation_read.child_grants(
                app_home,
                storage_provider,
                runtime_loading_result,
                prepared.agent_provider_plugin_id,
                exact_agent_run_grant_selectors(prepared),
            )
            if records is not NotImplemented:
                return require_exact_agent_run_grant_records(prepared, records)
            storage_session = preparation_read.child_session
        if storage_session is None:
            facts = read_published_scoped_admission(
                app_home,
                storage_provider=storage_provider,
                runtime_loading_result=runtime_loading_result,
                selectors=exact_agent_run_grant_selectors(prepared),
            )
            if facts is not NotImplemented:
                return require_exact_agent_run_grant_records(
                    prepared, tuple(f.record for f in facts.scoped_grants)
                )
        # A supplied session belongs to the enclosing fresh boundary. Never
        # retain it or carry its grant result into another operation.
        with (
            permission_read_session(
                app_home,
                storage_provider,
                runtime_loading_result=runtime_loading_result,
            )
            if storage_session is None
            else nullcontext(storage_session)
        ) as session:
            _require_exact_agent_run_grants_in_session(session, prepared)
    except (PermissionGrantReadError, ScopedPermissionGrantReadError) as exc:
        raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON) from exc


def exact_agent_run_grant_selectors(prepared):
    grants = [
        ScopedPermissionGrant(
            caller_plugin_id=prepared.agent_provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=prepared.model_authority_scope.schema_id,
            authority_scope_digest=prepared.model_authority_scope.digest,
        )
    ]
    if prepared.caller_plugin_id is not None:
        grants.insert(
            0,
            ScopedPermissionGrant(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=prepared.authority_scope.schema_id,
                authority_scope_digest=prepared.authority_scope.digest,
            ),
        )
    return tuple(grants)


def _require_exact_agent_run_grants_in_session(session, prepared) -> None:
    session.require_coherent_read()
    records = read_current_scoped_grants(
        session.scoped_permissions, exact_agent_run_grant_selectors(prepared)
    )
    require_exact_agent_run_grant_records(prepared, records)


def require_exact_agent_run_grant_records(prepared, records):
    if prepared.caller_plugin_id is not None:
        agent_record, model_record = records
        if (
            agent_record is None
            or agent_record.status is not ScopedPermissionGrantStatus.ACTIVE
            or agent_record.risk_class is not RiskClass.HIGH
            or agent_record.authority_scope != prepared.authority_scope.payload
        ):
            raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON)
    else:
        (model_record,) = records
    if (
        model_record is None
        or model_record.status is not ScopedPermissionGrantStatus.ACTIVE
        or model_record.risk_class is not RiskClass.HIGH
        or model_record.authority_scope != prepared.model_authority_scope.payload
    ):
        raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON)


def invocation_result(
    *,
    app_home: Path | None,
    decision: Any,
    caller_plugin_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    state: str,
    reason: str,
    agent_run_invocation_id: str | None = None,
    lifecycle: AgentRunLifecycle | None = None,
    child_model_invocation_id: str | None = None,
    model_invocation_terminal_event_id: str | None = None,
    model_input_message_ids: tuple[str, ...] = (),
    response_envelope: Any | None = None,
    trace_event: Event | None = None,
) -> AgentRunInvocationResult:
    initiator_kind = (
        AGENT_RUN_PLUGIN_INITIATOR_KIND
        if caller_plugin_id is not None
        else AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND
    )
    initiator_id = (
        caller_plugin_id if caller_plugin_id is not None else AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
    )
    return AgentRunInvocationResult(
        app_home=app_home,
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=decision.origin,
        command_allowed=decision.allowed,
        command_reason=decision.reason,
        initiator_kind=initiator_kind,
        initiator_id=initiator_id,
        caller_plugin_id=caller_plugin_id,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
        invocation_state=state,
        invocation_reason=reason,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=None if lifecycle is None else lifecycle.job_id,
        run_id=None if lifecycle is None else lifecycle.run_id,
        move_id=None if lifecycle is None else lifecycle.move_id,
        child_model_invocation_id=child_model_invocation_id,
        model_invocation_terminal_event_id=model_invocation_terminal_event_id,
        model_input_message_ids=model_input_message_ids,
        response_envelope=response_envelope,
        trace_event_id=None if trace_event is None else trace_event.id,
        trace_event_sequence=None if trace_event is None else trace_event.sequence,
    )


def admitted_http_binding(preparation, session, scope):
    """Recheck the reserved HTTP request in the writer creating its Job, Run and Move."""
    from .model_authority import (
        AUTHORITY_SERVICE_UNAVAILABLE_REASON,
        AgentRunModelAuthorityRejected,
        AgentRunModelAuthorityUnavailable,
    )

    runtime, prepared = preparation.runtime_loading_result, preparation.binding
    try:
        current = revalidate_prepared_agent_run_binding(runtime_snapshot=runtime, prepared=prepared)
    except AgentRunHandlerMissingError:
        return "handler_missing", HANDLER_MISSING_REASON
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return "not_routed", NOT_ROUTED_REASON
    exact = exact_agent_run_grant_selectors(current)
    requirements = ()
    if agent_run_execution_profile_uses_conversation_history(current.execution_profile):
        requirements = derived_from_prepared(
            app_home=preparation.app_home, prepared=current
        ).requirements
    selectors = tuple(dict.fromkeys((*exact, *(r.grant() for r in requirements))))
    try:
        with runtime_authority_snapshot(
            home=preparation.app_home,
            runtime_loading_result=runtime,
            storage_provider=preparation._storage_provider,
            storage_session=session,
            transaction_scope=scope,
        ):
            _require_grant_set(session, runtime, current, exact, requirements, selectors)
    except AgentRunAuthorityUnavailable, AgentRunModelAuthorityRejected, PermissionGrantReadError:
        return "admission_denied", ADMISSION_DENIED_REASON
    except AgentRunModelAuthorityUnavailable, ScopedPermissionGrantReadError:
        return "unavailable", AUTHORITY_SERVICE_UNAVAILABLE_REASON
    return None


def current_http_preparation(preparation):
    from .model_authority import (
        _HISTORY_AUTHORITY_READER,
        require_prepared_agent_run_conversation_history_authority,
    )

    return (
        type(preparation) is _PreparedAgentRunInvocation
        and preparation.decision.allowed
        and preparation.decision.origin == LOCAL_HTTP_COMMAND_ORIGIN
        and preparation.decision.command_name == AGENT_RUN_INVOKE_COMMAND
        and preparation.binding.caller_plugin_id is None
        and has_native_scoped_reader(preparation._storage_provider)
        and preparation.runtime_loading_result._publication_metadata is not None
        and require_prepared_agent_run_conversation_history_authority is _HISTORY_AUTHORITY_READER
    )


def require_initial_grants(*, home, runtime, prepared, storage_provider):
    """Admit both grant sets on one selected snapshot before starting a run."""
    from .model_authority import (
        _HISTORY_AUTHORITY_READER,
        AUTHORITY_SERVICE_UNAVAILABLE_REASON,
        AgentRunModelAuthorityUnavailable,
        require_prepared_agent_run_conversation_history_authority,
    )

    history = agent_run_execution_profile_uses_conversation_history(prepared.execution_profile)
    if (
        not history
        or not has_native_scoped_reader(storage_provider)
        or require_prepared_agent_run_conversation_history_authority
        is not _HISTORY_AUTHORITY_READER
    ):
        require_exact_agent_run_grants(
            app_home=home,
            prepared=prepared,
            runtime_loading_result=runtime,
            storage_provider=storage_provider,
        )
        if history:
            require_prepared_agent_run_conversation_history_authority(
                home=home,
                runtime_snapshot=runtime,
                prepared=prepared,
                storage_provider=storage_provider,
            )
        return
    exact = exact_agent_run_grant_selectors(prepared)
    requirements = derived_from_prepared(app_home=home, prepared=prepared).requirements
    selectors = tuple(dict.fromkeys((*exact, *(r.grant() for r in requirements))))
    acquisition_error = None
    try:
        facts = read_published_scoped_admission(
            home,
            storage_provider=storage_provider,
            runtime_loading_result=runtime,
            selectors=selectors,
        )
    except (PermissionGrantReadError, ScopedPermissionGrantReadError) as exc:
        acquisition_error = exc
        # Only the original owner distinguishes an unreadable history grant from
        # an unreadable leaf. Reacquire and classify the exact grants there.
        facts = NotImplemented
    if facts is not NotImplemented:
        return _validate_grant_set(
            runtime,
            prepared,
            exact,
            requirements,
            selectors,
            tuple(f.record for f in facts.scoped_grants),
        )
    with permission_read_session(home, storage_provider, runtime_loading_result=runtime) as session:
        try:
            with runtime_authority_snapshot(
                home=home,
                runtime_loading_result=runtime,
                storage_provider=storage_provider,
                storage_session=session,
            ):
                _require_grant_set(session, runtime, prepared, exact, requirements, selectors)
        except ScopedPermissionGrantReadError as exc:
            raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    if acquisition_error is not None:
        raise AgentRunModelAuthorityUnavailable(
            AUTHORITY_SERVICE_UNAVAILABLE_REASON
        ) from acquisition_error


def _require_grant_set(session, runtime, prepared, exact, requirements, selectors):
    from .model_authority import (
        AUTHORITY_SERVICE_UNAVAILABLE_REASON,
        AgentRunModelAuthorityUnavailable,
    )

    try:
        rows = read_current_scoped_grants(session.scoped_permissions, selectors)
    except (
        PermissionGrantReadError,
        ScopedPermissionGrantReadError,
        PermissionValidationError,
        ScopedPermissionValidationError,
    ) as error:
        if not requirements:
            raise AgentRunAuthorityUnavailable(
                "Exact agent run authority is unavailable."
            ) from error
        # On a failed combined acquisition preserve the separate owners' original
        # classifications. A malformed history-only fact is storage unavailability.
        try:
            leaf = read_current_scoped_grants(session.scoped_permissions, exact)
            require_exact_agent_run_grant_records(prepared, leaf)
        except (PermissionGrantReadError, ScopedPermissionGrantReadError) as exc:
            raise AgentRunAuthorityUnavailable("Exact agent run authority is unavailable.") from exc
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from error
    _validate_grant_set(runtime, prepared, exact, requirements, selectors, rows)


def _validate_grant_set(runtime, prepared, exact, requirements, selectors, rows):
    from .model_authority import (
        AUTHORITY_MISSING_REASON,
        AUTHORITY_SERVICE_UNAVAILABLE_REASON,
        AgentRunModelAuthorityRejected,
        AgentRunModelAuthorityUnavailable,
        _revalidate_history_prepared_binding,
    )

    by_grant = dict(zip(selectors, rows, strict=True))
    require_exact_agent_run_grant_records(prepared, tuple(by_grant[key] for key in exact))
    if requirements:
        _revalidate_history_prepared_binding(runtime_snapshot=runtime, prepared=prepared)
        records = tuple(by_grant[requirement.grant()] for requirement in requirements)
        try:
            validate_record_scopes(records, requirements=requirements)
        except (
            ScopedPermissionGrantReadError,
            PermissionValidationError,
            ScopedPermissionValidationError,
        ) as exc:
            raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
        if not _all_active(records):
            raise AgentRunModelAuthorityRejected(AUTHORITY_MISSING_REASON)


def current_model_disclosure(
    session, *, home, runtime, prepared, context_request, storage_provider=None
):
    """Validate the binding, leaf, optional agent and history grants at this exit."""
    try:
        current = revalidate_prepared_agent_run_binding(runtime_snapshot=runtime, prepared=prepared)
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return "unavailable"
    exact = exact_agent_run_grant_selectors(current)
    history = ()
    if agent_run_execution_profile_uses_conversation_history(current.execution_profile):
        history = derived_from_prepared(app_home=home, prepared=current).requirements
    historical = tuple(requirement.grant() for requirement in history)
    grants = tuple(dict.fromkeys((*exact, *historical)))
    if session is None:
        try:
            result = read_published_scoped_admission(
                home,
                storage_provider=storage_provider,
                runtime_loading_result=runtime,
                selectors=grants,
                context=context_request,
            )
        except PermissionGrantReadError, ScopedPermissionGrantReadError:
            return "unavailable"
        if result is NotImplemented:
            return NotImplemented
        facts, context = (result, None) if context_request is None else result
        try:
            _validate_grant_set(
                runtime,
                current,
                exact,
                history,
                grants,
                tuple(f.record for f in facts.scoped_grants),
            )
        except AgentRunAuthorityUnavailable:
            return "authority_denied"
        return context
    session.require_coherent_read()
    try:
        _require_grant_set(session, runtime, current, exact, history, grants)
    except AgentRunAuthorityUnavailable:
        return "authority_denied"
    return (
        None
        if context_request is None
        else session.context_currentness_facts(context_request, scope=None)
    )
