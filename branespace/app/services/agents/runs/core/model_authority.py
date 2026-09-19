from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.authority_selection import (
    PreparedSequentialAgentRunAuthoritySelection,
    SequentialAgentRunAuthoritySelectionUnavailable,
    prepare_sequential_agent_run_authority_selection,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.serialization.json_codec import JsonCodecError
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.conversation_history_authority import (
    ConversationHistoryEgressAuthorityScope,
    ConversationHistoryEgressAuthorityValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantStore
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

from .bindings import (
    AgentRunBindingError,
    PreparedAgentRunBinding,
    prepare_agent_run_surface_binding,
    revalidate_prepared_agent_run_binding,
)
from .dtos import AgentRunModelAuthorityGrantResult, AgentRunModelAuthorityResult

AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND = "kernel.agent_runs.model_authority.grant"
AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND = "kernel.agent_runs.model_authority.revoke"

LEAF_MODEL_GRANT_KIND = "leaf_model"
CONVERSATION_HISTORY_GRANT_KIND = "conversation_history"
MEMORY_RETENTION_GRANT_KIND = "memory_retention"
MEMORY_EMBEDDING_GRANT_KIND = "memory_embedding"
IMAGE_GENERATION_GRANT_KIND = "image_generation"
WEB_SEARCH_GRANT_KIND = "web_search"

_NATIVE_TOOL_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
)
_NATIVE_TOOL_COMPANION_PROFILES = {
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
    ),
}

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized."
PROFILE_BINDING_REJECTED_REASON = "Selected Agent Run profile is unavailable."
PROFILE_OWNERSHIP_CHANGED_REASON = "Selected Agent Run profile provider ownership changed."
AUTHORITY_ACTIVE_REASON = "Exact model authorization is active."
AUTHORITY_MISSING_REASON = "Exact model authorization has not been granted."
AUTHORITY_REVOKED_REASON = "Exact model authorization was revoked."
AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = (
    "Exact model authorization outcome is unknown; inspect before another command."
)
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = (
    "Exact model authorization revoke outcome is unknown; inspect before another command."
)
AUTHORITY_SERVICE_UNAVAILABLE_REASON = "Exact model authorization service is unavailable."

_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
    )
)


class AgentRunModelAuthorityError(RuntimeError):
    """Base error for exact direct-Agent-Run model authority operations."""


class AgentRunModelAuthorityRejected(AgentRunModelAuthorityError):
    """Raised when the selected composition cannot safely derive exact authority."""


class AgentRunModelAuthorityUnavailable(AgentRunModelAuthorityError):
    """Raised when exact authority state cannot be read or changed safely."""


class AgentRunModelAuthorityOutcomeUnknown(AgentRunModelAuthorityUnavailable):
    """Raised when a mutation may have committed but its outcome is not provable."""


@dataclass(frozen=True, slots=True, repr=False)
class _AuthorityRequirement:
    kind: str
    caller_plugin_id: str
    scope_schema_id: str
    scope: Mapping[str, Any]
    scope_digest: str
    capability_name: str
    risk_class: RiskClass
    provider_id: str
    provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None

    def grant(self) -> ScopedPermissionGrant:
        return ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.scope_schema_id,
            authority_scope_digest=self.scope_digest,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AuthoritySelection:
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    selected_model_id: str
    model_provider_risk_class: RiskClass
    model_provider_class: str
    model_data_egress_class: str
    model_connection_type_id: str | None
    execution_profile: str
    binding_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class _DerivedAgentRunModelAuthority:
    app_home: Path
    selection: _AuthoritySelection
    requirements: tuple[_AuthorityRequirement, ...]


def inspect_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    plugin_source_roots: tuple[Path, ...] = (),
    command_origin: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_authority_agent_provider_id: str | None = None,
    expected_conversation_authority_agent_provider_plugin_id: str | None = None,
    memory_mode: str = "disabled",
    memory_plugin_id: str | None = None,
    memory_recall_provider_id: str | None = None,
    memory_observe_provider_id: str | None = None,
    memory_scope_id: str | None = None,
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> AgentRunModelAuthorityResult:
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
        conversation_authority_agent_selection=(
            conversation_authority_agent_provider_id,
            expected_conversation_authority_agent_provider_plugin_id,
        ),
        plugin_source_roots=plugin_source_roots,
        memory_selection=(
            memory_mode,
            memory_plugin_id,
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
        image_generation_selection=(
            image_generation_provider_id,
            image_generation_provider_plugin_id,
            image_generation_model_id,
        ),
        web_search_selection=(
            web_search_provider_id,
            web_search_provider_plugin_id,
            web_search_model_id,
        ),
    )
    try:
        records = _read_required_snapshot(derived)
    except AgentRunModelAuthorityError:
        raise
    except (ScopedPermissionGrantReadError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="inspect",
        state=_conjunction_state(records),
        records=records,
    )


def grant_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    plugin_source_roots: tuple[Path, ...] = (),
    command_origin: str,
    actor_id: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_authority_agent_provider_id: str | None = None,
    expected_conversation_authority_agent_provider_plugin_id: str | None = None,
    memory_mode: str = "disabled",
    memory_plugin_id: str | None = None,
    memory_recall_provider_id: str | None = None,
    memory_observe_provider_id: str | None = None,
    memory_scope_id: str | None = None,
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> AgentRunModelAuthorityResult:
    _require_command_allowed(
        AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
        conversation_authority_agent_selection=(
            conversation_authority_agent_provider_id,
            expected_conversation_authority_agent_provider_plugin_id,
        ),
        plugin_source_roots=plugin_source_roots,
        memory_selection=(
            memory_mode,
            memory_plugin_id,
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
        image_generation_selection=(
            image_generation_provider_id,
            image_generation_provider_plugin_id,
            image_generation_model_id,
        ),
        web_search_selection=(
            web_search_provider_id,
            web_search_provider_plugin_id,
            web_search_model_id,
        ),
    )
    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            existing = _read_required_from_store(grant_store, derived)
            already_granted = _all_active(existing)
            reactivated = any(
                record is not None and record.status is ScopedPermissionGrantStatus.REVOKED
                for record in existing
            )
            records = ScopedPermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant_many(
                requests=tuple(
                    ScopedPermissionGrantRequest(
                        grant=requirement.grant(),
                        authority_scope=requirement.scope,
                    )
                    for requirement in derived.requirements
                ),
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunModelAuthorityOutcomeUnknown(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (
        ConversationHistoryEgressAuthorityValidationError,
        PermissionValidationError,
        ScopedPermissionValidationError,
    ) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    except (JsonCodecError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="grant",
        state=_conjunction_state(records),
        records=records,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    plugin_source_roots: tuple[Path, ...] = (),
    command_origin: str,
    actor_id: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_authority_agent_provider_id: str | None = None,
    expected_conversation_authority_agent_provider_plugin_id: str | None = None,
    memory_mode: str = "disabled",
    memory_plugin_id: str | None = None,
    memory_recall_provider_id: str | None = None,
    memory_observe_provider_id: str | None = None,
    memory_scope_id: str | None = None,
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
    grant_kind: str | None = None,
) -> AgentRunModelAuthorityResult:
    _require_command_allowed(
        AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
        conversation_authority_agent_selection=(
            conversation_authority_agent_provider_id,
            expected_conversation_authority_agent_provider_plugin_id,
        ),
        plugin_source_roots=plugin_source_roots,
        memory_selection=(
            memory_mode,
            memory_plugin_id,
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
        image_generation_selection=(
            image_generation_provider_id,
            image_generation_provider_plugin_id,
            image_generation_model_id,
        ),
        web_search_selection=(
            web_search_provider_id,
            web_search_provider_plugin_id,
            web_search_model_id,
        ),
    )
    # A history-profile revoke intentionally targets only its added history grant.
    # The legacy operation still targets its sole leaf-model grant.
    if derived.selection.execution_profile in _NATIVE_TOOL_PROFILES:
        targets = tuple(
            requirement for requirement in derived.requirements if requirement.kind == grant_kind
        )
        if len(targets) != 1:
            raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
        target = targets[0]
    else:
        if grant_kind is not None:
            raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
        target = derived.requirements[-1]
    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            result = ScopedPermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=target.caller_plugin_id,
                capability_name=target.capability_name,
                risk_class=target.risk_class,
                authority_scope_schema_id=target.scope_schema_id,
                authority_scope_digest=target.scope_digest,
                actor_id=actor_id,
            )
            records = _read_required_from_store(grant_store, derived)
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunModelAuthorityOutcomeUnknown(AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    except (JsonCodecError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="revoke",
        state="revoked",
        records=records,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def require_prepared_agent_run_conversation_history_authority_in_transaction(
    *,
    grants: ScopedPermissionGrantStore,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> None:
    """Revalidate both exact grants through the caller's current transaction.

    The caller owns the transaction. Conversation-history selection invokes this
    function with a grant store bound to the same transaction used for candidate
    selection, materialization, handle issuance, and the durable selection fact.
    """

    current = _revalidate_history_prepared_binding(
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    derived = _derived_from_prepared(app_home=Path("."), prepared=current)
    try:
        records = _read_required_from_store(grants, derived)
    except AgentRunModelAuthorityError:
        raise
    except (JsonCodecError, PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    if not _all_active(records):
        raise AgentRunModelAuthorityRejected(AUTHORITY_MISSING_REASON)


def require_prepared_agent_run_conversation_history_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> None:
    """Revalidate both exact grants in one fresh snapshot before model custody."""

    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        raise AgentRunModelAuthorityUnavailable(HOME_NOT_INITIALIZED_REASON)
    current = _revalidate_history_prepared_binding(
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    derived = _derived_from_prepared(app_home=app_home, prepared=current)
    try:
        records = _read_required_snapshot(derived)
    except AgentRunModelAuthorityError:
        raise
    except (ScopedPermissionGrantReadError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    if not _all_active(records):
        raise AgentRunModelAuthorityRejected(AUTHORITY_MISSING_REASON)


def _require_command_allowed(
    command_name: str,
    *,
    command_origin: str,
    actor_id: str,
) -> None:
    try:
        _COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc


def _derive_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    plugin_source_roots: tuple[Path, ...],
    command_origin: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str,
    conversation_authority_agent_selection: tuple[str | None, str | None],
    memory_selection: tuple[
        str,
        str | None,
        str | None,
        str | None,
        str | None,
    ],
    image_generation_selection: tuple[str | None, str | None, str | None],
    web_search_selection: tuple[str | None, str | None, str | None],
) -> _DerivedAgentRunModelAuthority:
    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        raise AgentRunModelAuthorityUnavailable(HOME_NOT_INITIALIZED_REASON)
    image_selection = _optional_native_tool_selection(image_generation_selection)
    web_selection = _optional_native_tool_selection(web_search_selection)
    prepared_memory_selection = _memory_selection(memory_selection)
    if execution_profile in _NATIVE_TOOL_PROFILES:
        companion_selection = _required_companion_agent_selection(
            conversation_authority_agent_selection
        )
        return _derive_native_tool_authority(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            command_origin=command_origin,
            agent_provider_id=agent_provider_id,
            expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
            model_provider_id=model_provider_id,
            expected_model_provider_plugin_id=expected_model_provider_plugin_id,
            model_id=model_id,
            execution_profile=execution_profile,
            conversation_authority_agent_selection=companion_selection,
            memory_selection=prepared_memory_selection,
            image_generation_selection=image_selection,
            web_search_selection=web_selection,
        )
    if (
        image_selection is not None
        or web_selection is not None
        or prepared_memory_selection is not None
        or any(value is not None for value in conversation_authority_agent_selection)
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    try:
        prepared = prepare_agent_run_surface_binding(
            runtime_snapshot=current_runtime_loading_result(runtime_snapshot),
            command_origin=command_origin,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            execution_profile=execution_profile,
        )
    except AgentRunBindingError as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    if (
        prepared.agent_provider_plugin_id != expected_agent_provider_plugin_id
        or prepared.model_provider_plugin_id != expected_model_provider_plugin_id
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_OWNERSHIP_CHANGED_REASON)
    return _derived_from_prepared(app_home=app_home, prepared=prepared)


def _optional_native_tool_selection(
    selection: tuple[str | None, str | None, str | None],
) -> tuple[str, str, str] | None:
    if type(selection) is not tuple or len(selection) != 3:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    if all(value is None for value in selection):
        return None
    if not all(type(value) is str and value and value == value.strip() for value in selection):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    return cast(tuple[str, str, str], selection)


def _required_companion_agent_selection(
    selection: tuple[str | None, str | None],
) -> tuple[str, str]:
    if (
        type(selection) is not tuple
        or len(selection) != 2
        or not all(type(value) is str and value and value == value.strip() for value in selection)
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    return cast(tuple[str, str], selection)


def _memory_selection(
    selection: tuple[str, str | None, str | None, str | None, str | None],
) -> tuple[str, str, str, str] | None:
    if type(selection) is not tuple or len(selection) != 5:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    mode, *selectors = selection
    if mode == "disabled":
        if any(value is not None for value in selectors):
            raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
        return None
    if mode != "bound" or not all(
        type(value) is str and value and value == value.strip() for value in selectors
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    return cast(tuple[str, str, str, str], tuple(selectors))


def _derive_native_tool_authority(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    command_origin: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str,
    conversation_authority_agent_selection: tuple[str, str],
    memory_selection: tuple[str, str, str, str] | None,
    image_generation_selection: tuple[str, str, str] | None,
    web_search_selection: tuple[str, str, str] | None,
) -> _DerivedAgentRunModelAuthority:
    if type(runtime_snapshot) is not MountedPluginRuntime:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    companion_provider_id, expected_companion_plugin_id = conversation_authority_agent_selection
    try:
        prepared_sequential = prepare_sequential_agent_run_authority_selection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=runtime_snapshot,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            execution_profile=execution_profile,
            memory_selection=memory_selection,
            image_generation_selection=image_generation_selection,
            web_search_selection=web_search_selection,
        )
        prepared_companion = prepare_agent_run_surface_binding(
            runtime_snapshot=current_runtime_loading_result(runtime_snapshot),
            command_origin=command_origin,
            agent_provider_id=companion_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            execution_profile=_NATIVE_TOOL_COMPANION_PROFILES[execution_profile],
        )
    except (AgentRunBindingError, SequentialAgentRunAuthoritySelectionUnavailable) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    if (
        prepared_sequential.agent_provider_id != agent_provider_id
        or prepared_sequential.agent_provider_plugin_id != expected_agent_provider_plugin_id
        or prepared_sequential.execution_profile != execution_profile
        or prepared_sequential.model_provider_id != model_provider_id
        or prepared_sequential.model_provider_plugin_id != expected_model_provider_plugin_id
        or prepared_sequential.model_id != model_id
        or prepared_companion.agent_provider_id != companion_provider_id
        or prepared_companion.agent_provider_plugin_id != expected_companion_plugin_id
        or prepared_companion.execution_profile
        != _NATIVE_TOOL_COMPANION_PROFILES[execution_profile]
        or prepared_companion.model_provider_id != model_provider_id
        or prepared_companion.model_provider_plugin_id != expected_model_provider_plugin_id
        or prepared_companion.selected_model_id != model_id
        or prepared_companion.agent_provider_plugin_id
        != prepared_sequential.agent_provider_plugin_id
        or prepared_companion.model_provider_id != prepared_sequential.model_provider_id
        or prepared_companion.model_provider_plugin_id
        != prepared_sequential.model_provider_plugin_id
        or prepared_companion.selected_model_id != prepared_sequential.model_id
        or prepared_companion.model_authority_scope != (prepared_sequential.model_authority_scope)
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_OWNERSHIP_CHANGED_REASON)
    try:
        return _derived_from_sequential_selection(
            app_home=app_home,
            prepared=prepared_sequential,
            companion=prepared_companion,
        )
    except ConversationHistoryEgressAuthorityValidationError as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc


def _derived_from_sequential_selection(
    *,
    app_home: Path,
    prepared: PreparedSequentialAgentRunAuthoritySelection,
    companion: PreparedAgentRunBinding,
) -> _DerivedAgentRunModelAuthority:
    selection = _AuthoritySelection(
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.model_id,
        model_provider_risk_class=prepared.model_provider_risk_class,
        model_provider_class=prepared.model_provider_class,
        model_data_egress_class=prepared.model_data_egress_class,
        model_connection_type_id=prepared.model_connection_type_id,
        execution_profile=prepared.execution_profile,
        binding_digest=prepared.binding_digest,
    )
    history = ConversationHistoryEgressAuthorityScope.from_parts(
        execution_profile=companion.execution_profile,
        agent_provider_id=companion.agent_provider_id,
        agent_provider_plugin_id=companion.agent_provider_plugin_id,
        model_authority_scope=companion.model_authority_scope,
        agent_run_binding=companion.binding,
    )
    requirements = [
        _model_requirement(
            kind=LEAF_MODEL_GRANT_KIND,
            scope=companion.model_authority_scope,
            selection=selection,
        ),
        _model_requirement(
            kind=CONVERSATION_HISTORY_GRANT_KIND,
            scope=history,
            selection=selection,
        ),
    ]
    if prepared.memory is not None:
        requirements.extend(
            _AuthorityRequirement(
                kind=requirement.kind,
                caller_plugin_id=requirement.caller_plugin_id,
                scope_schema_id=requirement.authority_scope_schema_id,
                scope=requirement.authority_scope,
                scope_digest=requirement.authority_scope_digest,
                capability_name=requirement.capability_name,
                risk_class=requirement.risk_class,
                provider_id=requirement.provider_id,
                provider_plugin_id=requirement.provider_plugin_id,
                model_id=requirement.model_id,
                provider_class=requirement.provider_class,
                data_egress_class=requirement.data_egress_class,
                connection_type_id=requirement.connection_type_id,
            )
            for requirement in prepared.memory.requirements
        )
    if prepared.image_generation is not None:
        requirements.append(
            _native_tool_requirement(
                kind=IMAGE_GENERATION_GRANT_KIND,
                prepared=prepared.image_generation,
                caller_plugin_id=selection.agent_provider_plugin_id,
            )
        )
    if prepared.web_search is not None:
        requirements.append(
            _native_tool_requirement(
                kind=WEB_SEARCH_GRANT_KIND,
                prepared=prepared.web_search,
                caller_plugin_id=selection.agent_provider_plugin_id,
            )
        )
    return _DerivedAgentRunModelAuthority(
        app_home=app_home,
        selection=selection,
        requirements=tuple(requirements),
    )


def _model_requirement(
    *,
    kind: str,
    scope: ModelInferenceAuthorityScope | ConversationHistoryEgressAuthorityScope,
    selection: _AuthoritySelection,
) -> _AuthorityRequirement:
    return _AuthorityRequirement(
        kind=kind,
        caller_plugin_id=selection.agent_provider_plugin_id,
        scope_schema_id=scope.schema_id,
        scope=scope.payload,
        scope_digest=scope.digest,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=selection.model_provider_risk_class,
        provider_id=selection.model_provider_id,
        provider_plugin_id=selection.model_provider_plugin_id,
        model_id=selection.selected_model_id,
        provider_class=selection.model_provider_class,
        data_egress_class=selection.model_data_egress_class,
        connection_type_id=selection.model_connection_type_id,
    )


def _native_tool_requirement(
    *,
    kind: str,
    prepared: PreparedSequentialNativeTool,
    caller_plugin_id: str,
) -> _AuthorityRequirement:
    binding = prepared.binding.payload
    authority = prepared.authority_scope
    return _AuthorityRequirement(
        kind=kind,
        caller_plugin_id=caller_plugin_id,
        scope_schema_id=authority.schema_id,
        scope=authority.payload,
        scope_digest=authority.digest,
        capability_name=binding["capability_name"],
        risk_class=prepared.resolved.provider.risk_class,
        provider_id=binding["provider_id"],
        provider_plugin_id=binding["provider_plugin_id"],
        model_id=binding["model_id"],
        provider_class=binding["provider_class"],
        data_egress_class=binding["data_egress_class"],
        connection_type_id=binding["connection_type_id"],
    )


def _derived_from_prepared(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
) -> _DerivedAgentRunModelAuthority:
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


def _revalidate_history_prepared_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> PreparedAgentRunBinding:
    if not agent_run_execution_profile_uses_conversation_history(prepared.execution_profile):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    try:
        return revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_snapshot,
            prepared=prepared,
        )
    except AgentRunBindingError as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc


def _read_required_snapshot(
    derived: _DerivedAgentRunModelAuthority,
) -> tuple[ScopedPermissionGrantRecord | None, ...]:
    records = read_scoped_permission_grant_snapshot(
        database_path(derived.app_home),
        grants=tuple(requirement.grant() for requirement in derived.requirements),
    )
    _validate_record_scopes(records, requirements=derived.requirements)
    return records


def _read_required_from_store(
    store: ScopedPermissionGrantStore,
    derived: _DerivedAgentRunModelAuthority,
) -> tuple[ScopedPermissionGrantRecord | None, ...]:
    records = tuple(
        store.get(
            caller_plugin_id=requirement.caller_plugin_id,
            capability_name=requirement.capability_name,
            risk_class=requirement.risk_class,
            authority_scope_schema_id=requirement.scope_schema_id,
            authority_scope_digest=requirement.scope_digest,
        )
        for requirement in derived.requirements
    )
    _validate_record_scopes(records, requirements=derived.requirements)
    return records


def _validate_record_scopes(
    records: Sequence[ScopedPermissionGrantRecord | None],
    *,
    requirements: Sequence[_AuthorityRequirement],
) -> None:
    if len(records) != len(requirements):
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON)
    if any(
        record is not None and record.authority_scope != requirement.scope
        for record, requirement in zip(records, requirements, strict=True)
    ):
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON)


def _all_active(records: Sequence[ScopedPermissionGrantRecord | None]) -> bool:
    return bool(records) and all(
        record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE
        for record in records
    )


def _conjunction_state(records: Sequence[ScopedPermissionGrantRecord | None]) -> str:
    if _all_active(records):
        return "active"
    if any(record is None for record in records):
        return "missing"
    return "revoked"


def _result(
    derived: _DerivedAgentRunModelAuthority,
    *,
    operation: str,
    state: str,
    records: Sequence[ScopedPermissionGrantRecord | None],
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> AgentRunModelAuthorityResult:
    selection = derived.selection
    reason = {
        "active": AUTHORITY_ACTIVE_REASON,
        "missing": AUTHORITY_MISSING_REASON,
        "revoked": AUTHORITY_REVOKED_REASON,
    }[state]
    tool_aware = selection.execution_profile in _NATIVE_TOOL_PROFILES
    required_grants = tuple(
        AgentRunModelAuthorityGrantResult(
            kind=requirement.kind,
            state=("missing" if record is None else record.status.value),
            authority_scope_schema_id=requirement.scope_schema_id,
            authority_scope_digest=requirement.scope_digest,
            caller_plugin_id=requirement.caller_plugin_id if tool_aware else None,
            capability_name=requirement.capability_name if tool_aware else None,
            risk_class=requirement.risk_class.value if tool_aware else None,
            provider_id=requirement.provider_id if tool_aware else None,
            provider_plugin_id=requirement.provider_plugin_id if tool_aware else None,
            model_id=requirement.model_id if tool_aware else None,
            provider_class=requirement.provider_class if tool_aware else None,
            data_egress_class=requirement.data_egress_class if tool_aware else None,
            connection_type_id=requirement.connection_type_id if tool_aware else None,
        )
        for requirement, record in zip(derived.requirements, records, strict=True)
    )
    return AgentRunModelAuthorityResult(
        app_home=derived.app_home,
        operation=operation,
        state=state,
        reason=reason,
        agent_provider_id=selection.agent_provider_id,
        agent_provider_plugin_id=selection.agent_provider_plugin_id,
        model_provider_id=selection.model_provider_id,
        model_provider_plugin_id=selection.model_provider_plugin_id,
        model_id=selection.selected_model_id,
        provider_class=selection.model_provider_class,
        data_egress_class=selection.model_data_egress_class,
        connection_type_id=selection.model_connection_type_id,
        caller_plugin_id=selection.agent_provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=selection.model_provider_risk_class.value,
        execution_profile=selection.execution_profile,
        binding_digest=selection.binding_digest,
        required_grants=required_grants,
        conjunction_active=_all_active(records),
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )
