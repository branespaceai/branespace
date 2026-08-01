"""Exact Sub-goal-1 fixture-computer currentness proof."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import Any, NoReturn

from branespace.app.runtime.plugin_runtime_artifact_filesystem import (
    PluginRuntimeArtifactError,
)
from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.computer_executions.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.plugin_runtime.computer_facets import (
    ComputerProviderRuntimeFacet,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    ComputerResourcePreparationIdentity,
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
)

from .currentness_contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
)
from .host_custody import _sequential_exact_host_loading_result

_COMMON_BINDING_FIELDS = (
    "capability_name",
    "host_generation_id",
    "provider_id",
    "provider_plugin_id",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "contract_steward_plugin_id",
    "contract_id",
    "contract_digest",
    "runtime_sidecar_steward_plugin_id",
    "runtime_sidecar_contract_id",
    "runtime_sidecar_contract_digest",
    "resource_reference",
    "provider_resource_id",
    "resource_descriptor_revision",
    "resource_descriptor_digest",
    "physical_resource_lock_id",
    "principal_class",
    "principal_digest",
    "trust_class",
    "containment",
    "policy_digest",
    "limits_digest",
)


class _ComputerRuntimeIdentityDrift(ValueError):
    """The healthy fresh runtime no longer contains the sealed computer facet."""


class SequentialFixtureComputerCurrentnessProof:
    """Mounted-resource proof for the internal, non-eligible Sub-goal-1 slice."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_catalog",
        "_direct_binding",
        "_facet_identity",
        "_identity",
        "_lock",
        "_mounted_runtime",
        "_runtime_artifact_paths",
        "_source_roots",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        direct_binding: ComputerExecutionBinding,
        identity: ComputerResourcePreparationIdentity,
        facet_identity: tuple[object, ...],
        runtime_artifact_paths: tuple[str, ...],
    ) -> None:
        if _guard is not _FIXTURE_COMPUTER_PROOF_GUARD:
            raise TypeError("fixture computer currentness proofs must be host-minted.")
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._catalog = mounted_runtime.computer_resources
        self._binding = binding
        self._authority_scope = authority_scope
        self._direct_binding = direct_binding
        self._identity = identity
        self._facet_identity = facet_identity
        self._runtime_artifact_paths = runtime_artifact_paths
        self._lock = RLock()

    def inspect_fixture_computer_currentness(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        delegation: SequentialRunDelegation,
        run_id: str,
        host_generation_id: str,
        output_flow_id: str,
    ) -> SequentialExecutionCurrentnessResult:
        if (
            binding is not self._binding
            or authority_scope is not self._authority_scope
            or type(delegation) is not SequentialRunDelegation
            or type(run_id) is not str
            or host_generation_id != self._direct_binding.host_generation_id
            or output_flow_id != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        try:
            scope = delegation.scope.payload
            if (
                run_id != scope["run_id"]
                or scope["computer_binding_digest"] != binding.computer_binding_digest
                or scope["physical_resource_lock_id"]
                != self._direct_binding.physical_resource_lock_id
                or scope["principal_digest"] != self._direct_binding.principal_digest
                or scope["policy_digest"] != self._direct_binding.policy_digest
                or scope["limits_digest"] != self._direct_binding.limits_digest
                or scope["computer_output_flow_id"] != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
                or authority_scope.payload["computer_output_flow_id"]
                != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
                or delegation.allowance_reserved != 0
                or delegation.next_allowance_ordinal != 1
                or delegation.active_operation_id is not None
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        with self._lock:
            return self._inspect_mounted_resource()

    def __copy__(self) -> NoReturn:
        raise TypeError("fixture computer currentness proof is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("fixture computer currentness proof is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("fixture computer currentness proof is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("fixture computer currentness proof is nonserializable.")

    def __repr__(self) -> str:
        return "<sequential fixture computer currentness proof>"

    def _inspect_mounted_resource(self) -> SequentialExecutionCurrentnessResult:
        try:
            if (
                type(self._catalog) is not MountedComputerResourceCatalog
                or self._mounted_runtime.computer_resources is not self._catalog
                or self._catalog.host_generation_id != self._identity.host_generation_id
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            fresh_runtime = load_plugin_runtime_providers(
                home=self._app_home,
                plugin_source_roots=self._source_roots,
            )
            if (
                type(fresh_runtime) is not PluginRuntimeLoadingResult
                or runtime_admission_unavailable_reason(
                    fresh_runtime,
                    caller_plugin_id=self._direct_binding.provider_plugin_id,
                )
                is not None
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            fresh_facet = _one_current_facet(
                fresh_runtime,
                provider_id=self._direct_binding.provider_id,
                provider_plugin_id=self._direct_binding.provider_plugin_id,
            )
            if _facet_identity(fresh_facet) != self._facet_identity:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            stage = verify_plugin_runtime_artifact_stage(
                app_home=self._app_home,
                plugin_id=self._direct_binding.provider_plugin_id,
                runtime_artifact_revision=self._direct_binding.runtime_artifact_revision,
            )
            if tuple(artifact.path for artifact in stage.artifacts) != self._runtime_artifact_paths:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            durable_quarantine_ids = durable_quarantined_computer_resource_lock_ids(
                home=self._app_home,
            )
            if self._direct_binding.physical_resource_lock_id in durable_quarantine_ids:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            prepared = self._catalog.prepare_resource(
                resource_reference=self._identity.resource_reference,
                identity=self._identity,
                durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids,
            )
            if (
                type(prepared) is not PreparedComputerResource
                or type(prepared.binding) is not ComputerExecutionBinding
                or prepared.binding != self._direct_binding
                or not _sequential_binding_matches_direct(
                    sequential=self._binding.computer_binding,
                    direct=prepared.binding,
                )
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except PluginRuntimeArtifactError, RuntimeArtifactValidationError:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except _ComputerRuntimeIdentityDrift:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        return SEQUENTIAL_EXECUTION_CURRENT


_FIXTURE_COMPUTER_PROOF_GUARD = object()


def _mint_sequential_fixture_computer_currentness_from_prepared_resource(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_resource: PreparedComputerResource,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> SequentialFixtureComputerCurrentnessProof:
    """Mint fixture proof only from one catalog-created, freshly prepared resource."""

    try:
        home = resolve_home(app_home)
        roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(prepared_resource) is not PreparedComputerResource
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
        ):
            raise ValueError
        catalog = mounted_runtime.computer_resources
        direct = prepared_resource.binding
        if (
            type(catalog) is not MountedComputerResourceCatalog
            or type(direct) is not ComputerExecutionBinding
            or catalog.host_generation_id != direct.host_generation_id
            or not _sequential_binding_matches_direct(
                sequential=binding.computer_binding,
                direct=direct,
            )
            or binding.payload["host_generation_id"] != direct.host_generation_id
            or authority_scope.payload["binding_digest"] != binding.digest
            or authority_scope.payload["computer_output_flow_id"]
            != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
        ):
            raise ValueError
        mounted_loading = _sequential_exact_host_loading_result(
            mounted_runtime=mounted_runtime,
            app_home=home,
            source_roots=roots,
        )
        if (
            type(mounted_loading) is not PluginRuntimeLoadingResult
            or mounted_loading is not mounted_runtime.loading_result
        ):
            raise ValueError
        facet = _one_current_facet(
            mounted_loading,
            provider_id=direct.provider_id,
            provider_plugin_id=direct.provider_plugin_id,
        )
        recipe = facet.supervisor_launch_recipe
        if recipe is None:
            raise ValueError
        identity = ComputerResourcePreparationIdentity(
            host_generation_id=direct.host_generation_id,
            resource_reference=direct.resource_reference,
            physical_resource_lock_id=direct.physical_resource_lock_id,
            binding_digest=direct.binding_digest,
            policy_digest=direct.policy_digest,
            limits_digest=direct.limits_digest,
        )
        proof = SequentialFixtureComputerCurrentnessProof(
            _guard=_FIXTURE_COMPUTER_PROOF_GUARD,
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            binding=binding,
            authority_scope=authority_scope,
            direct_binding=direct,
            identity=identity,
            facet_identity=_facet_identity(facet),
            runtime_artifact_paths=recipe.runtime_artifact_paths,
        )
        initial = proof._inspect_mounted_resource()
        if initial is not SEQUENTIAL_EXECUTION_CURRENT:
            raise ValueError
        return proof
    except Exception:
        raise RuntimeError("fixture computer currentness proof is unavailable.") from None


def _one_current_facet(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
    provider_plugin_id: str,
) -> ComputerProviderRuntimeFacet:
    matches = tuple(
        facet
        for facet in runtime.computer_provider_runtime_facets
        if getattr(facet, "provider_id", None) == provider_id
        and getattr(facet, "provider_plugin_id", None) == provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ComputerProviderRuntimeFacet:
        raise _ComputerRuntimeIdentityDrift
    return matches[0]


def _facet_identity(facet: ComputerProviderRuntimeFacet) -> tuple[object, ...]:
    if type(facet) is not ComputerProviderRuntimeFacet:
        raise TypeError
    sidecar = facet.contract_sidecar
    recipe = facet.supervisor_launch_recipe
    if recipe is None:
        raise ValueError
    return (
        facet.provider,
        facet.activated_manifest_digest,
        facet.runtime_artifact_revision,
        sidecar,
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.capability_name,
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        recipe.runtime_artifact_paths,
        recipe.runtime_entrypoint,
        recipe.contract_sidecar_identity,
    )


def _sequential_binding_matches_direct(
    *,
    sequential: Any,
    direct: ComputerExecutionBinding,
) -> bool:
    try:
        platform_family = "windows" if direct.platform_family == "windows" else "posix"
        return sequential["platform_family"] == platform_family and all(
            sequential[field_name] == getattr(direct, field_name)
            for field_name in (_COMMON_BINDING_FIELDS)
        )
    except Exception:
        return False


def _canonical_source_roots(value: Any) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError
    return roots
