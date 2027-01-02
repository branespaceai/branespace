"""Pure host admission joins for a closed selected Run observation.

These functions do not acquire storage or run provider callbacks. The operation
owner must prove its runtime/remote boundaries and supply their fresh detached
facts; this module never stores a successful admission between boundaries.
"""

from threading import get_ident

from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRuntimeEvidence,
    _exact_manifest,
    _require_provided_package,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.tools.agent.authority.run_admission import ToolLeafConsumerRequirement
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolGrantFacts,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant


def require_model_release_facts(owner, facts, evidence, source_binding_digests):
    """Re-evaluate the original parent, contract, policy and exact grant joins."""
    if (
        owner._closed
        or get_ident() != owner._owner_thread
        or owner._requirements is None
        or type(facts) is not FunctionToolCurrentnessFacts
        or facts.history != owner._history
        or facts.request.history != owner._history
        or (facts.request.job_id, facts.request.run_id) != (owner._job_id, owner._run_id)
        or type(evidence) is not FunctionToolRuntimeEvidence
        or type(source_binding_digests) is not tuple
        or len(set(source_binding_digests)) != len(source_binding_digests)
        or not set(source_binding_digests) <= {item.digest for item in owner._bindings.bindings}
    ):
        raise FunctionToolAdmissionError("tool_run_admission_unavailable")
    runtime, caller = evidence.runtime, owner._execution_facts.caller_plugin_id
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or not runtime.active_capabilities.has_plugin(caller)
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=caller) is not None
    ):
        raise FunctionToolAdmissionError("tool_runtime_unavailable")
    run, job = facts.run, facts.job
    if (
        run is None
        or job is None
        or (run.id, job.id) != (owner._run_id, owner._job_id)
        or run.job_id != job.id
        or run.state is not RunState.RUNNING
        or job.state is not JobState.RUNNING
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
    ):
        raise FunctionToolAdmissionError("tool_run_not_live")
    release = owner._require_agent(runtime, evidence.activated_manifests)
    reviewed_scope = getattr(facts.request, "reviewed_model_scope", None)
    if reviewed_scope is not None and facts.reviewed_model_digest != scoped_authority_scope_digest(
        reviewed_scope
    ):
        raise FunctionToolAdmissionError("tool_model_compatibility_stale")
    owner._require_model_contract(
        runtime, evidence.activated_manifests, detached=True, reviewed_scope=reviewed_scope
    )
    for expected in (owner._execution_facts.model_scope, owner._execution_facts.context_scope):
        require_grant_facts(
            facts,
            caller,
            "model.infer",
            RiskClass.HIGH,
            expected.schema_id,
            expected.digest,
            expected.payload_bytes,
        )
    pinned = {
        item.payload["saved_profile_tool_binding_digest"]: item.digest
        for item in owner._requirements
    }
    for binding, use, leaf in zip(
        owner._bindings.bindings, owner._use_scopes, owner._leaf_scopes, strict=True
    ):
        if binding.digest not in source_binding_digests:
            continue
        risk = owner._require_leaf_metadata(evidence, binding, leaf)
        value = binding.payload
        manifest = _exact_manifest(
            evidence,
            value["provider_plugin_id"],
            value["activated_manifest_digest"],
            value["runtime_artifact_revision"],
        )
        if (
            value["source_class"] == "typed_capability"
            and value["schema_version"] == 1
            and value["authentication_class"] != "oauth_bearer"
            and manifest.manifest.connection_types
        ):
            raise FunctionToolAdmissionError("tool_connection_scope_unavailable")
        _require_provided_package(
            manifest,
            capability=value["capability_name"],
            steward=value["contract_steward_plugin_id"],
            contract_id=value["contract_id"],
            contract_digest=value["contract_digest"],
            risk=risk,
        )
        for capability, risk, scope in (
            ("agent.run.tool_use", RiskClass.CRITICAL, use),
            (value["capability_name"], RiskClass(value["effective_policy"]["risk_floor"]), leaf),
        ):
            require_grant_facts(
                facts,
                caller,
                capability,
                risk,
                scope.schema_id,
                scoped_authority_scope_digest(scope.payload),
                canonical_json_bytes(scope.payload),
            )
        requirement = ToolLeafConsumerRequirement.from_bound_run(
            bindings=owner._bindings,
            binding_id=value["binding_id"],
            execution_profile=owner._binding.payload["execution_profile"],
            job_id=owner._job_id,
            run_id=owner._run_id,
            worker_generation=owner._worker_generation,
            agent_release=release,
        )
        if pinned.get(binding.digest) != requirement.digest:
            raise FunctionToolAdmissionError("tool_leaf_requirement_stale")


def require_grant_facts(facts, caller, capability, risk, schema_id, digest, payload_bytes):
    """Match one requested canonical record, never a remembered grant verdict."""
    selector = ScopedPermissionGrant(caller, capability, risk, schema_id, digest)
    matches = [
        item
        for item in facts.grants
        if type(item) is FunctionToolGrantFacts and item.selector == selector
    ]
    if len(matches) != 1:
        raise FunctionToolAdmissionError("tool_scoped_grant_required")
    record = matches[0].record
    if (
        record is None
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
        or type(matches[0].event_revision) is not int
        or matches[0].event_revision < 1
        or (
            record.caller_plugin_id,
            record.capability_name,
            record.risk_class,
            record.authority_scope_schema_id,
            record.authority_scope_digest,
        )
        != (caller, capability, risk, schema_id, digest)
        or effective_scoped_grant(facts.history, record, matches[0].event_revision) is None
    ):
        raise FunctionToolAdmissionError("tool_scoped_grant_required")
    if canonical_json_bytes(record.authority_scope) != payload_bytes:
        raise FunctionToolAdmissionError("tool_scoped_grant_invalid")
