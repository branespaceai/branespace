from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.permissions.storage import (
    read_published_scoped_admission,
    runtime_authority_snapshot,
    runtime_authority_transaction,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    AGENT_RUN_CAPABILITY_NAME,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.conversation_history_authority import (
    ConversationHistoryEgressAuthorityScope,
    ConversationHistoryEgressAuthorityValidationError,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)

from .bindings import (
    AgentRunBindingError,
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
)
from .dtos import (
    AgentRunAuthorityCommandResult,
    _authority_review,
    _AuthorityRequirement,
    _AuthoritySelection,
    _DerivedAgentRunModelAuthority,
)

AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = "Agent run authority grant outcome is unknown."
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = "Agent run authority revoke outcome is unknown."
AUTHORITY_GRANT_FAILED_REASON = "Agent run authority grant failed."
AUTHORITY_REVOKE_FAILED_REASON = "Agent run authority revoke failed."

AGENT_RUN_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class AgentRunAuthorityCommandError(RuntimeError):
    """Raised when exact agent-run authority cannot be granted or revoked."""


class AgentRunAuthorityOutcomeUnknown(AgentRunAuthorityCommandError):
    """The authority transaction or its acknowledgement could not be confirmed."""


@dataclass(frozen=True, slots=True)
class DerivedAgentRunAuthority:
    app_home: Path
    prepared_binding: PreparedAgentRunBinding
    runtime: PluginRuntimeLoadingResult = field(repr=False)
    storage_provider: PluginRuntimeStorageProvider = field(repr=False)


def grant_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> AgentRunAuthorityCommandResult:
    require_agent_run_authority_command_allowed(
        AGENT_RUN_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_agent_run_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            grant_store = session.scoped_permissions
            existing, _ = grant_store.get_current_with_event_revision(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
            already_granted = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.ACTIVE
            )
            reactivated = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.REVOKED
            )
            record = ScopedPermissionGrantService(
                grants=grant_store,
                events=session.events,
                transactions=session.transactions,
            ).grant_in_current_transaction(
                scope=transaction_scope,
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityOutcomeUnknown(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON) from exc

    return _result_from_derived_authority(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> AgentRunAuthorityCommandResult:
    require_agent_run_authority_command_allowed(
        AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_agent_run_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
            result = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke_in_current_transaction(
                scope=transaction_scope,
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityOutcomeUnknown(AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_REVOKE_FAILED_REASON) from exc

    status = (
        result.record.status.value
        if result.record is not None
        else ScopedPermissionGrantStatus.REVOKED.value
    )
    return _result_from_derived_authority(
        derived=derived,
        operation="revoke",
        status=status,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def require_agent_run_authority_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        AGENT_RUN_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(command_name=command_name, origin=command_origin, actor_id=actor_id)
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc


def derive_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> DerivedAgentRunAuthority:
    if storage_provider is None:
        raise TypeError("Authority commands require startup-supplied storage.")
    app_home = resolve_home(home)
    try:
        runtime_snapshot = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
        )
    except CoreStorageUnavailable, ConversationStorageError, PluginConfigurationStorageError:
        raise AgentRunAuthorityCommandError("Selected authority storage is unavailable.") from None
    try:
        prepared = prepare_agent_run_binding(
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
    except AgentRunBindingError as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    return DerivedAgentRunAuthority(
        app_home=app_home,
        prepared_binding=prepared,
        runtime=runtime_snapshot,
        storage_provider=storage_provider,
    )


def _result_from_derived_authority(
    *,
    derived: DerivedAgentRunAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> AgentRunAuthorityCommandResult:
    prepared = derived.prepared_binding
    return AgentRunAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=prepared.caller_plugin_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class=prepared.agent_provider.risk_class.value,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        execution_profile=prepared.execution_profile,
        binding_digest=prepared.binding.digest,
        authority_scope_schema_id=prepared.authority_scope.schema_id,
        authority_scope_digest=prepared.authority_scope.digest,
        model_authority_scope_schema_id=prepared.model_authority_scope.schema_id,
        model_authority_scope_digest=prepared.model_authority_scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )


def read_current_scoped_grants(store, grants):
    """Validate each current row against its canonical event in the caller's snapshot."""
    return tuple(record for record, _ in read_current_grant_set(store, tuple(grants)))


def read_required_from_store(store, derived):
    records = read_current_scoped_grants(
        store, tuple(requirement.grant() for requirement in derived.requirements)
    )
    validate_record_scopes(records, requirements=derived.requirements)
    return records


def read_required_with_review(store, derived):
    states = read_current_grant_set(
        store, tuple(requirement.grant() for requirement in derived.requirements),
    )
    records = tuple(record for record, _ in states)
    validate_record_scopes(records, requirements=derived.requirements)
    return records, _authority_review(derived, states)


def read_required_snapshot(derived, *, runtime_snapshot, storage_provider):
    runtime = current_runtime_loading_result(runtime_snapshot)
    selectors = tuple(requirement.grant() for requirement in derived.requirements)
    if len(set(selectors)) == len(selectors):
        facts = read_published_scoped_admission(derived.app_home, storage_provider=storage_provider,
                                                runtime_loading_result=runtime, selectors=selectors)
        if facts is not NotImplemented:
            records = tuple(f.record for f in facts.scoped_grants)
            validate_record_scopes(records, requirements=derived.requirements)
            return records
    with runtime_authority_snapshot(
        home=derived.app_home, storage_provider=storage_provider, runtime_loading_result=runtime,
    ) as session:
        return read_required_from_store(session.scoped_permissions, derived)


def validate_record_scopes(records: Sequence, *, requirements: Sequence):
    if len(records) != len(requirements) or any(
        record is not None and record.authority_scope != requirement.scope
        for record, requirement in zip(records, requirements, strict=True)
    ):
        raise ScopedPermissionGrantReadError("Exact authority state is unavailable.")


def with_compaction_authority(
    derived,
    *,
    session,
    runtime,
    preset_id,
    expected_revision,
    expected_digest,
    require_review=False,
):
    """Join exact saved Profile retention and summary grants in the caller's snapshot."""
    from branespace.app.services.models.context.provider import read_compaction_selection
    from branespace.kernel.domain.governance.permissions import RiskClass
    from branespace.kernel.domain.model_context.budgets import ContextBudgetError

    from .model_authority import PROFILE_BINDING_REJECTED_REASON, AgentRunModelAuthorityRejected

    if preset_id is None and expected_revision is None and expected_digest is None:
        return derived
    record = session.presets.get(preset_id) if type(preset_id) is str else None
    if record is None and type(preset_id) is str:
        record = session.agent_profile_presets.get(preset_id)
    selected = derived.selection
    if (
        record is None
        or record.status.value != "active"
        or record.revision != expected_revision
        or any(
            getattr(record.document, field) != value
            for field, value in (
                ("agent_provider_id", selected.agent_provider_id),
                ("agent_provider_plugin_id", selected.agent_provider_plugin_id),
                ("model_provider_id", selected.model_provider_id),
                ("model_provider_plugin_id", selected.model_provider_plugin_id),
                ("model_id", selected.selected_model_id),
            )
        )
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    try:
        compact = read_compaction_selection(session=session, runtime=runtime, record=record)
    except ContextBudgetError:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from None
    if (
        require_review or expected_digest is not None
    ) and expected_digest != compact.authority.digest:
        raise AgentRunModelAuthorityRejected("Profile compaction review changed.")
    extra = tuple(
        _AuthorityRequirement(
            kind=kind,
            caller_plugin_id=caller,
            scope_schema_id=authority.schema_id,
            scope=authority.payload,
            scope_digest=authority.digest,
            capability_name=capability,
            risk_class=RiskClass.HIGH,
            provider_id=provider,
            provider_plugin_id=plugin,
            model_id=selected.selected_model_id,
            provider_class=provider_class,
            data_egress_class=egress,
            connection_type_id=connection,
        )
        for kind, caller, capability, authority, provider, plugin, provider_class, egress, connection in (
            (
                "context_compaction",
                selected.agent_provider_plugin_id,
                "context.compact",
                compact.authority,
                compact.authority.provider_id,
                compact.authority.provider_plugin_id,
                "local_runtime",
                "none",
                None,
            ),
            (
                "compaction_summary",
                compact.authority.provider_plugin_id,
                "model.infer",
                compact.summary_authority,
                selected.model_provider_id,
                selected.model_provider_plugin_id,
                selected.model_provider_class,
                selected.model_data_egress_class,
                selected.model_connection_type_id,
            ),
        )
    )
    return replace(
        derived,
        requirements=(*derived.requirements, *extra),
        compaction_configuration_revision=compact.configuration_revision,
    )


def derived_from_prepared(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
) -> _DerivedAgentRunModelAuthority:
    from .model_authority import (
        CONVERSATION_HISTORY_GRANT_KIND,
        LEAF_MODEL_GRANT_KIND,
        PROFILE_BINDING_REJECTED_REASON,
        AgentRunModelAuthorityRejected,
    )

    selection = _AuthoritySelection(
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        model_provider_risk_class=prepared.model_provider.risk_class,
        model_provider_class=prepared.model_authority.provider_class,
        model_data_egress_class=prepared.model_authority.data_egress_class,
        model_connection_type_id=prepared.model_authority.connection_type_id,
        execution_profile=prepared.execution_profile,
        binding_digest=prepared.binding.digest,
    )
    requirements = [
        _AuthorityRequirement(
            kind=LEAF_MODEL_GRANT_KIND,
            caller_plugin_id=prepared.agent_provider_plugin_id,
            scope_schema_id=prepared.model_authority_scope.schema_id,
            scope=prepared.model_authority_scope.payload,
            scope_digest=prepared.model_authority_scope.digest,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=prepared.model_provider.risk_class,
            provider_id=prepared.model_provider_id,
            provider_plugin_id=prepared.model_provider_plugin_id,
            model_id=prepared.selected_model_id,
            provider_class=prepared.model_authority.provider_class,
            data_egress_class=prepared.model_authority.data_egress_class,
            connection_type_id=prepared.model_authority.connection_type_id,
        )
    ]
    if agent_run_execution_profile_uses_conversation_history(prepared.execution_profile):
        try:
            history_scope = ConversationHistoryEgressAuthorityScope.from_parts(
                execution_profile=prepared.execution_profile,
                agent_provider_id=prepared.agent_provider_id,
                agent_provider_plugin_id=prepared.agent_provider_plugin_id,
                model_authority_scope=prepared.model_authority_scope,
                agent_run_binding=prepared.binding,
            )
        except ConversationHistoryEgressAuthorityValidationError as exc:
            raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
        requirements.append(
            _AuthorityRequirement(
                kind=CONVERSATION_HISTORY_GRANT_KIND,
                caller_plugin_id=prepared.agent_provider_plugin_id,
                scope_schema_id=history_scope.schema_id,
                scope=history_scope.payload,
                scope_digest=history_scope.digest,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=prepared.model_provider.risk_class,
                provider_id=prepared.model_provider_id,
                provider_plugin_id=prepared.model_provider_plugin_id,
                model_id=prepared.selected_model_id,
                provider_class=prepared.model_authority.provider_class,
                data_egress_class=prepared.model_authority.data_egress_class,
                connection_type_id=prepared.model_authority.connection_type_id,
            )
        )
    return _DerivedAgentRunModelAuthority(
        app_home=app_home,
        selection=selection,
        requirements=tuple(requirements),
    )
