"""Transport-neutral current-host commands for the opt-in function-tool family."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.agents.tools.preparation.options import (
    FunctionToolConnectionOptionsUnavailable,
    FunctionToolOptionsCatalog,
    FunctionToolOptionsConflict,
    FunctionToolOptionsResult,
    FunctionToolOptionsUnavailable,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    remote_tool_invocation_scope,
)
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    new_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.scopes import ToolUseAuthorityScope
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)

from .dtos import (
    SequentialAgentRunCompositionPresetMutationResult,
    SequentialAgentRunFunctionToolPresetListResult,
    SequentialAgentRunFunctionToolPresetResult,
)
from .function_tool_choices import query_function_tool_composition_choices
from .function_tool_dependencies import (
    FunctionToolSavedLeafDependents,
    read_function_tool_leaf_dependents,
)
from .queries import preset_result

_COMMAND_PREFIX = "kernel.agent_run.function_tool_composition_presets."
_COMMAND_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(_COMMAND_PREFIX + operation, ("local.cli", "local.http"))
        for operation in ("create", "replace", "delete")
    )
)
_DOCUMENT_FIELDS = (
    {field.name for field in fields(SequentialAgentRunCompositionPresetDocumentV5)}
    - {"computer_selection_id"}
) | {"computer_resource_reference", "execution_profile"}
_MODEL_CONTRACTS = {
    FUNCTION_TOOLS_PROFILE: "model.infer.tools.v1",
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE: "model.infer.contextual_tools.v1",
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: "model.infer.contextual_tools.v2",
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: "model.infer.contextual_tools.v3",
    UNIFIED_FUNCTION_TOOLS_PROFILE: "model.infer.contextual_tools.v4",
}


class FunctionToolPresetError(RuntimeError):
    pass


class FunctionToolPresetConflict(FunctionToolPresetError):
    pass


class FunctionToolPresetConnectionReviewRequired(FunctionToolPresetConflict):
    pass


class FunctionToolPresetUnavailable(FunctionToolPresetError):
    pass


class FunctionToolPresetOutcomeUnknown(FunctionToolPresetUnavailable):
    pass


class FunctionToolPresetNotFound(FunctionToolPresetError):
    pass


class FunctionToolPresetService:
    def __init__(
        self,
        *,
        home: Path | None,
        storage_provider,
        expected_history=None,
        plugin_source_roots: tuple[Path, ...] = (),
        mounted_runtime: MountedPluginRuntime | None = None,
        remote_catalog: RemoteCatalogDiscovery | None = None,
    ) -> None:
        if storage_provider is None:
            raise TypeError("Profile configuration requires selected storage.")
        self._storage, self._history = storage_provider, expected_history
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        self._catalog = (
            FunctionToolOptionsCatalog(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=mounted_runtime,
                remote_catalog=remote_catalog,
            )
            if type(mounted_runtime) is MountedPluginRuntime
            else None
        )

    def composition_choices(self, *, execution_profile: str):
        with _errors():
            model_contract = _model_contract(execution_profile)
            self._require_mounted()
            return query_function_tool_composition_choices(
                home=self._home,
                roots=self._roots,
                mounted=self._mounted,
                execution_profile=execution_profile,
                model_contract_id=model_contract,
            )

    def tool_options(
        self,
        *,
        model_provider_id: str,
        model_id: str,
        execution_profile: str,
        preset_id: str | None = None,
        preset_revision: str | None = None,
        remote_catalog_operation_ids: Sequence[str] = (),
        purpose: str = "selection",
    ) -> FunctionToolOptionsResult:
        with _errors():
            model_contract = _model_contract(execution_profile)
            self._require_mounted()
            return self._catalog.issue(
                model_provider_id=model_provider_id,
                model_id=model_id,
                model_contract_id=model_contract,
                preset_id=preset_id,
                preset_revision=preset_revision,
                remote_catalog_operation_ids=remote_catalog_operation_ids,
                preview_only=purpose == "preview",
            )

    def get(self, preset_id: str) -> SequentialAgentRunFunctionToolPresetResult:
        with _errors(), self._read() as storage:
            return preset_result(_required(storage.agent_profile_presets, preset_id))

    def inspect_with_connections(self, preset_id):
        """Profile, saved-account labels and renewal eligibility in one snapshot."""
        from branespace.app.services.agents.tools.preparation.selection import (
            historical_tool_catalogs,
        )

        with _errors(), self._read() as storage:
            record = _required(storage.agent_profile_presets, preset_id)
            result = preset_result(record)
            remote = [b for b in result.function_tool_bindings if b["source_class"] == "remote_mcp"]
            if not remote:
                return result, {}, set()
            storage.require_coherent_read()
            catalogs = historical_tool_catalogs(storage.catalog_operations, remote)
            connections = {key: value.payload["connection_id"] for key, value in catalogs.items()}
            return result, connections, self._renewable_bindings(storage, record.document, catalogs)

    def _renewable_bindings(self, storage, document, catalogs):
        """A missing new scope cannot establish that the previous permissions were active."""
        from branespace.app.services.agents.tools.authority.grants import read_current_grant_set

        if not catalogs or self._mounted is None:
            return set()
        try:
            generation = self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            )
            if generation is None:
                return set()
            caller = document.agent_provider_plugin_id
            (agent,) = (a for a in generation.activated_manifest_digests if a.plugin_id == caller)
            required, typed = {}, []
            for binding in document.function_tool_bindings.bindings:
                key = binding.payload["binding_id"]
                use = ToolUseAuthorityScope.from_binding_set(
                    execution_profile=document.execution_profile,
                    agent_provider={
                        "provider_id": document.agent_provider_id,
                        "provider_plugin_id": caller,
                        "runtime_artifact_revision": agent.runtime_artifact_revision,
                    },
                    bindings=document.function_tool_bindings,
                    binding_id=key,
                )
                grant = ScopedPermissionGrant(
                    caller, "agent.run.tool_use", RiskClass.CRITICAL, use.schema_id, use.digest
                )
                if key in catalogs:
                    required[key] = (
                        catalogs[key].grant,
                        _saved_leaf_grant(document, binding),
                        grant,
                    )
                elif binding.payload["source_class"] == "typed_capability":
                    # The whole binding set changes the agent-use key, even for an unchanged tool.
                    typed.append(grant)
            grants = tuple(typed) + tuple(grant for group in required.values() for grant in group)
            states = read_current_grant_set(storage.scoped_permissions, grants)
            active = {
                grant
                for grant, (record, _) in zip(grants, states, strict=True)
                if record is not None and record.status.value == "active"
            }
            if not active.issuperset(typed):
                return set()
            return {key for key, group in required.items() if active.issuperset(group)}
        except Exception:
            # Keep the original account visible for repair, even if its grants cannot be read.
            return set()

    def list(
        self, *, limit: int = 50, after_preset_id: str | None = None
    ) -> SequentialAgentRunFunctionToolPresetListResult:
        with _errors():
            if type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError
            with self._read() as storage:
                records = storage.agent_profile_presets.list_records(
                    limit=limit + 1,
                    after_preset_id=after_preset_id,
                    include_deleted=False,
                    function_tools_only=True,
                )
            page = records[:limit]
            return SequentialAgentRunFunctionToolPresetListResult(
                presets=tuple(preset_result(record) for record in page),
                limit=limit,
                returned_count=len(page),
                next_after_preset_id=page[-1].preset_id if len(records) > limit and page else None,
            )

    def leaf_dependents(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        tool_binding_id: str,
        limit: int = 50,
        after_preset_id: str | None = None,
    ) -> FunctionToolSavedLeafDependents:
        """Inspect a saved MCP permission key without runtime or catalog custody."""
        with _errors(), self._read() as storage:
            require_correlation_id(tool_binding_id)
            revision = validate_preset_revision(expected_revision)
            store = storage.agent_profile_presets
            record = _required(store, preset_id)
            if record.revision != revision:
                raise FunctionToolPresetConflict
            binding = next(
                (
                    item
                    for item in record.document.function_tool_bindings.bindings
                    if item.payload["binding_id"] == tool_binding_id
                ),
                None,
            )
            if binding is None:
                raise FunctionToolPresetNotFound
            if binding.payload["source_class"] != "remote_mcp":
                raise FunctionToolPresetUnavailable
            grant = _saved_leaf_grant(record.document, binding)
            return FunctionToolSavedLeafDependents(
                record.preset_id,
                record.revision,
                record.status.value,
                tool_binding_id,
                read_function_tool_leaf_dependents(
                    store=store,
                    grant=grant,
                    limit=limit,
                    after_preset_id=after_preset_id,
                ),
            )

    def create(
        self,
        *,
        document: Mapping[str, object],
        tool_options_snapshot_id: str,
        tool_binding_ids: Sequence[str],
        command_origin: str,
        actor_id: str | None = None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        return self._save(
            "create",
            document=document,
            tool_options_snapshot_id=tool_options_snapshot_id,
            tool_binding_ids=tool_binding_ids,
            preset_id=None,
            expected_revision=None,
            command_origin=command_origin,
            actor_id=actor_id,
        )

    def replace(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: Mapping[str, object],
        tool_options_snapshot_id: str,
        tool_binding_ids: Sequence[str],
        command_origin: str,
        actor_id: str | None = None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        return self._save(
            "replace",
            document=document,
            tool_options_snapshot_id=tool_options_snapshot_id,
            tool_binding_ids=tool_binding_ids,
            preset_id=preset_id,
            expected_revision=expected_revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )

    def _save(
        self,
        operation,
        *,
        document,
        tool_options_snapshot_id,
        tool_binding_ids,
        preset_id,
        expected_revision,
        command_origin,
        actor_id,
    ):
        with _errors():
            _require_command(operation, command_origin, actor_id)
            self._require_mounted()
            if not isinstance(document, Mapping) or set(document) != _DOCUMENT_FIELDS:
                raise ValueError
            _model_contract(document["execution_profile"])
            with self._mounted.open_operation_scope() as scope:
                result = scope._run_while_active(
                    lambda: self._save_current(
                        operation,
                        dict(document),
                        tool_options_snapshot_id,
                        tool_binding_ids,
                        preset_id,
                        expected_revision,
                        command_origin,
                        actor_id,
                    )
                )
            # The canonical save is already committed. Warming is optional
            # local preparation and must never turn that success into an
            # ambiguous mutation response or acquire per-Run resources.
            if operation == "replace" and result.preset.revision != expected_revision:
                self._catalog.discard(tool_options_snapshot_id)
            try:
                from branespace.app.services.agents.tools.preparation.profile import (
                    warm_function_tool_profile_configuration,
                )

                warm_function_tool_profile_configuration(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    preset_id=result.preset.preset_id,
                    expected_revision=result.preset.revision,
                )
            except Exception:
                pass
            return result

    def _save_current(
        self,
        operation,
        values,
        snapshot_id,
        binding_ids,
        preset_id,
        expected_revision,
        command_origin,
        actor_id,
    ):
        with self._mutation() as (storage, history):
            store = storage.agent_profile_presets
            predecessor = None
            if operation == "replace":
                with storage.read_snapshot():
                    predecessor = store.get(preset_id)
                if predecessor is None or type(predecessor.document) not in {
                    SequentialAgentRunCompositionPresetDocumentV5,
                    SequentialAgentRunFunctionToolPresetDocument,
                }:
                    raise FunctionToolPresetNotFound

            def materialize():
                runtime = self._require_mounted()
                providers = [
                    provider
                    for provider in runtime.active_capabilities.descriptors_for("model.infer")
                    if provider.provider_id == values["model_provider_id"]
                ]
                if (
                    len(providers) != 1
                    or providers[0].provider_plugin_id != values["model_provider_plugin_id"]
                ):
                    raise ValueError
                bindings = self._catalog.resolve(
                    tool_options_snapshot_id=snapshot_id,
                    binding_ids=binding_ids,
                    model_provider_id=values["model_provider_id"],
                    model_id=values["model_id"],
                    model_contract_id=_model_contract(values["execution_profile"]),
                    preset_id=preset_id,
                    preset_revision=expected_revision,
                )
                quarantine = durable_quarantined_computer_resource_lock_ids(
                    home=self._home, storage_provider=runtime_storage_provider(self._home, runtime)
                )
                selection = self._mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                    resource_reference=values["computer_resource_reference"],
                    durable_quarantined_physical_resource_lock_ids=quarantine,
                )
                if self._require_mounted() is not runtime:
                    raise FunctionToolPresetConflict("function_tool_preset_runtime_changed")
                return SequentialAgentRunFunctionToolPresetDocument(
                    **{
                        key: value
                        for key, value in values.items()
                        if key != "computer_resource_reference"
                    },
                    computer_selection_id=selection,
                    function_tool_bindings=bindings,
                )

            document = materialize()
            transactions = _ProfileTransactions(storage, history, materialize, document)
            service = SequentialAgentRunCompositionPresetService(
                presets=store,
                events=storage.events,
                transactions=transactions,
                revision_use=storage.sequential_revision_use,
            )
            timestamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            arguments = dict(
                document=document,
                timestamp=timestamp,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            result = (
                service.create(preset_id=new_preset_id(), **arguments)
                if operation == "create"
                else (
                    service.replace_family
                    if type(predecessor.document) is SequentialAgentRunCompositionPresetDocumentV5
                    else service.replace
                )(preset_id=preset_id, expected_revision=expected_revision, **arguments)
            )
            return _mutation_result(result)

    def delete(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        command_origin: str,
        actor_id: str | None = None,
    ) -> SequentialAgentRunCompositionPresetMutationResult:
        with _errors():
            _require_command("delete", command_origin, actor_id)
            with self._mutation() as (storage, history):
                store = storage.agent_profile_presets
                with storage.read_snapshot():
                    _required(store, preset_id)
                service = SequentialAgentRunCompositionPresetService(
                    presets=store,
                    events=storage.events,
                    transactions=_ProfileTransactions(storage, history),
                    revision_use=storage.sequential_revision_use,
                )
                result = service.delete(
                    preset_id=preset_id,
                    expected_revision=expected_revision,
                    timestamp=datetime.now(UTC)
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z"),
                    command_origin=command_origin,
                    actor_id=actor_id,
                )
                return _mutation_result(result)

    def _require_mounted(self):
        if self._catalog is None or type(self._mounted) is not MountedPluginRuntime:
            raise FunctionToolPresetUnavailable("function_tool_preset_mounted_host_required")
        runtime = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        if runtime is None:
            raise FunctionToolPresetUnavailable("function_tool_preset_mounted_host_required")
        publication = runtime._publication_metadata
        if publication is None or publication.home != self._home:
            raise FunctionToolPresetUnavailable("function_tool_preset_mounted_host_required")
        with self._read() as storage:
            changes = storage.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
            if changes.invalidate_all or changes.changed_keys:
                raise FunctionToolPresetUnavailable("function_tool_preset_runtime_changed")
        return runtime

    def _require_history(self, storage):
        return storage.history.require_current(
            storage.admitted_history if self._history is None else self._history
        )

    @contextmanager
    def _read(self):
        from branespace.app.services.governance.connections.lifecycle.storage import (
            connection_read_session,
        )

        with connection_read_session(self._storage, expected_history=self._history) as storage:
            history = self._require_history(storage)
            yield storage
            storage.history.require_current(history)

    @contextmanager
    def _mutation(self):
        completed = False
        try:
            with self._storage.session() as storage:
                with storage.read_snapshot():
                    history = self._require_history(storage)
                yield storage, history
                completed = True
        except TransactionOutcomeUnknownError:
            raise
        except Exception:
            if completed:
                raise TransactionOutcomeUnknownError(
                    "Profile acknowledgement is unavailable."
                ) from None
            raise

    def close(self) -> None:
        if self._catalog is not None:
            self._catalog.close()


def _saved_leaf_grant(document, binding):
    authority = remote_tool_invocation_scope(binding)
    return ScopedPermissionGrant(
        document.agent_provider_plugin_id,
        "mcp.tool.invoke",
        RiskClass.CRITICAL,
        authority.schema_id,
        authority.digest,
    )


def _model_contract(execution_profile: object) -> str:
    if type(execution_profile) is not str or execution_profile not in _MODEL_CONTRACTS:
        raise ValueError("function_tool_preset_execution_profile_invalid")
    return _MODEL_CONTRACTS[execution_profile]


class _ProfileTransactions:
    """Recheck the complete non-authorizing selection after taking the write lock."""

    def __init__(self, storage, history, materialize=None, expected=None):
        self._storage, self._history = storage, history
        self._materialize, self._expected = materialize, expected

    @contextmanager
    def transaction(self):
        with self._storage.transaction() as scope:
            self._storage.history.require_current(self._history, scope=scope)
            if self._materialize is not None and self._materialize() != self._expected:
                raise FunctionToolPresetConflict("function_tool_preset_selection_changed")
            yield scope
            self._storage.history.require_current(self._history, scope=scope)


def _mutation_result(result):
    """The kernel transaction already settled; a lost response cannot reject it."""
    try:
        return SequentialAgentRunCompositionPresetMutationResult(
            preset_result(result.record), result.changed
        )
    except Exception:
        raise TransactionOutcomeUnknownError("Profile acknowledgement is unavailable.") from None


def _required(store, preset_id):
    record = store.get(preset_id)
    if record is None or type(record.document) is not SequentialAgentRunFunctionToolPresetDocument:
        raise FunctionToolPresetNotFound("function_tool_preset_not_found")
    return record


def _require_command(operation, origin, actor_id):
    _COMMAND_POLICY.require_allowed(CommandRequest(_COMMAND_PREFIX + operation, origin, actor_id))


@contextmanager
def _errors():
    try:
        yield
    except FunctionToolPresetError:
        raise
    except FunctionToolConnectionOptionsUnavailable:
        raise FunctionToolPresetConnectionReviewRequired(
            "connection_tools_review_required"
        ) from None
    except SequentialAgentRunCompositionPresetRevisionConflict, FunctionToolOptionsConflict:
        raise FunctionToolPresetConflict("function_tool_preset_selection_conflict") from None
    except TransactionOutcomeUnknownError:
        raise FunctionToolPresetOutcomeUnknown("function_tool_preset_outcome_unknown") from None
    except (
        ConversationStorageError,
        CoreStorageUnavailable,
        TransactionError,
        ProfilePreparationChangesUnavailable,
        FunctionToolOptionsUnavailable,
        MountedComputerResourcesUnavailable,
        PluginRuntimeOperationScopeUnavailable,
    ):
        raise FunctionToolPresetUnavailable("function_tool_preset_unavailable") from None
    except Exception:
        raise FunctionToolPresetError("function_tool_preset_rejected") from None
