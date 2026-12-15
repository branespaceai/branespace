"""Closed approval state rules. Persistence and trusted presenter verification are host-owned."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from branespace.kernel.domain.governance.remote_channels import (
    require_remote_approval_context,
    text_commitment,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
)
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    RESULT_DISCLOSURE_CLASS,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBindingSet,
    validate_connection_commitments,
)
from branespace.kernel.domain.tools.agent.declarations.policy import EFFECT_ORDER
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_OPERATION_APPROVAL_SECONDS,
    MAX_TOOL_CALLS,
    MAX_WEB_TOOL_REVIEW_SECONDS,
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    require_identifier,
    tool_timestamp,
)

TOOL_OPERATION_APPROVAL_SCHEMA_ID = "agent.run.tool_operation_approval.v1"
TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID = "agent.run.remote_tool_operation_approval.v1"
TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID = "agent.run.tool_delegated_operation_approval.v1"
TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID = "agent.run.tool_remembered_operation_approval.v1"
TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID = (
    "agent.run.typed_tool_remembered_operation_approval.v1"
)
TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID = "agent.run.tool_delegation_allowance.v1"
TOOL_APPROVAL_EVENT_SOURCE = "kernel.agent_tools"
TOOL_APPROVAL_EVENT_TYPE = "kernel.agent_tool.operation_approval.transitioned"
_EVENT_FIELDS = frozenset(
    {
        "schema_version",
        "revision",
        "approval_id",
        "expected_revision",
        "from_state",
        "to_state",
        "record_digest",
        "record",
        "run_id",
        "source_model_move_id",
        "transitioned_at",
    }
)
_PROVIDER_FIELDS = frozenset(
    {
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "capability_name",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
    }
)
_MODEL_FIELDS = frozenset(
    {
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)
_APPROVAL_FIELDS = CONNECTION_COMMITMENT_FIELDS | {
    "schema_id",
    "schema_version",
    "approval_id",
    "challenge_id",
    "state",
    "revision",
    "job_id",
    "run_id",
    "worker_generation",
    "source_model_move_id",
    "proposal_id",
    "call_ordinal",
    "execution_profile",
    "saved_profile_tool_binding_set_digest",
    "saved_profile_tool_binding_digest",
    "agent_use_scope_digest",
    "leaf_scope_schema_id",
    "leaf_scope_digest",
    "leaf_consumer_requirement_digest",
    "provider",
    "destination_model",
    "source_class",
    "authentication_class",
    "endpoint_digest",
    "canonical_request_digest",
    "trusted_rendering_digest",
    "effect_class",
    "data_egress_class",
    "result_disclosure_class",
    "presenter_origin",
    "presenter_session_id",
    "presenter_decision_proof_digest",
    "issued_at",
    "deadline",
    "nonce",
}
_REVISIONS = {
    "prepared": (1,),
    "approved": (2,),
    "consumed": (3,),
    "denied": (2,),
    "expired": (2, 3),
    "invalidated": (2, 3),
}
_TRANSITIONS = {
    "prepared": ("approved", "denied", "expired", "invalidated"),
    "approved": ("consumed", "expired", "invalidated"),
}
_ALLOWANCE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "saved_profile_tool_binding_set_digest",
        "saved_profile_tool_binding_digest",
        "destination_digest",
        "effect_class",
        "data_egress_class",
        "request_commitments",
        "rendered_request_digests",
        "maximum_call_count",
        "presenter_origin",
        "presenter_session_id",
        "presenter_decision_proof_digest",
        "issued_at",
        "deadline",
        "nonce",
    }
)


def _invalid() -> None:
    raise AgentToolContractValidationError("tool_approval_invalid")


def _object(value: Any, fields: frozenset[str] | set[str]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        _invalid()
    return value


_time = tool_timestamp


def _presenter(value: Mapping[str, Any], *, decision_required: bool, remote=False) -> None:
    if value["presenter_origin"] not in (
        ("remote.channel",) if remote else ("local.cli", "local.http")
    ):
        _invalid()
    require_correlation_id(value["presenter_session_id"])
    proof = value["presenter_decision_proof_digest"]
    if value["presenter_origin"] == "local.cli":
        if proof is not None:
            _invalid()
    elif decision_required and proof is None:
        _invalid()
    if proof is not None:
        require_digest(proof)


def _common(value: Mapping[str, Any], schema_id: str) -> None:
    if (
        value["schema_id"] != schema_id
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        _invalid()
    if value["execution_profile"] not in (
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    ):
        _invalid()
    for field, item in value.items():
        if field.endswith("digest") and item is not None:
            require_digest(item)
    for field in ("saved_profile_tool_binding_set_digest", "saved_profile_tool_binding_digest"):
        require_digest(value[field])
    require_correlation_id(value["nonce"])
    if (
        value["effect_class"] not in EFFECT_ORDER
        or value["data_egress_class"] not in MODEL_INFER_DATA_EGRESS_CLASSES
    ):
        _invalid()
    if _time(value["deadline"]) <= _time(value["issued_at"]):
        _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ToolOperationApproval:
    """A replayable content-free record, never a standalone dispatch permit."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        snapshot = bounded_json_value(self.payload, maximum_bytes=16_384)
        delegated = (
            isinstance(snapshot, Mapping)
            and snapshot.get("schema_id") == TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
        )
        remembered = isinstance(snapshot, Mapping) and snapshot.get("schema_id") in {
            TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
        }
        remote = (
            isinstance(snapshot, Mapping)
            and snapshot.get("schema_id") == TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID
        )
        fields = (
            _APPROVAL_FIELDS | {"delegation_allowance_id", "delegation_allowance_digest"}
            if delegated
            else _APPROVAL_FIELDS | {"remote_channel"}
            if remote
            else _APPROVAL_FIELDS
            | {
                "remembered_approval_id",
                "remembered_approval_revision",
                "remembered_approval_digest",
            }
            if remembered
            else _APPROVAL_FIELDS
        )
        value = _object(snapshot, fields)
        _common(
            value,
            TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
            if delegated
            else snapshot["schema_id"]
            if remembered
            else TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID
            if remote
            else TOOL_OPERATION_APPROVAL_SCHEMA_ID,
        )
        state = value["state"]
        if (
            not isinstance(state, str)
            or state not in _REVISIONS
            or type(value["revision"]) is not int
            or value["revision"] not in _REVISIONS[state]
        ):
            _invalid()
        for field in (
            "approval_id",
            "challenge_id",
            "job_id",
            "run_id",
            "worker_generation",
            "source_model_move_id",
            "proposal_id",
        ):
            require_correlation_id(value[field])
        if (
            type(value["call_ordinal"]) is not int
            or not 1 <= value["call_ordinal"] <= MAX_TOOL_CALLS
        ):
            _invalid()
        for field in (
            "agent_use_scope_digest",
            "leaf_scope_digest",
            "leaf_consumer_requirement_digest",
            "canonical_request_digest",
            "trusted_rendering_digest",
        ):
            require_digest(value[field])
        require_identifier(value["leaf_scope_schema_id"], versioned=True)
        provider = _object(value["provider"], _PROVIDER_FIELDS)
        for field, item in provider.items():
            if field.endswith("digest") or field == "runtime_artifact_revision":
                require_digest(item)
            else:
                require_identifier(item, versioned=field == "contract_id")
        model = _object(value["destination_model"], _MODEL_FIELDS)
        for field in ("provider_id", "provider_plugin_id"):
            require_identifier(model[field])
        model_id = bounded_text(model["model_id"], 255, minimum=1)
        if model_id != model_id.strip():
            _invalid()
        expected_scope = {
            FUNCTION_TOOLS_PROFILE: "model.infer.tools.authority_scope.v1",
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: "model.infer.contextual_tools.authority_scope.v1",
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
            UNIFIED_FUNCTION_TOOLS_PROFILE: UNIFIED_MODEL_TOOLS_SCOPE_ID,
        }[value["execution_profile"]]
        if model["authority_scope_schema_id"] != expected_scope:
            _invalid()
        require_digest(model["authority_scope_digest"])
        validate_connection_commitments(
            value,
            source_class=value["source_class"],
            authentication_class=value["authentication_class"],
        )
        if value["source_class"] == "remote_mcp":
            require_digest(value["endpoint_digest"])
            if (
                value["effect_class"] != "unclassified_external"
                or value["data_egress_class"] != "external_provider"
            ):
                _invalid()
        elif value["endpoint_digest"] is not None:
            # Typed destination is committed by its exact capability/connection
            # binding; an OAuth endpoint remains in its orthogonal resource join.
            _invalid()
        if value["result_disclosure_class"] != RESULT_DISCLOSURE_CLASS:
            _invalid()
        decided = state in ("approved", "consumed", "denied") or value["revision"] == 3
        _presenter(value, decision_required=decided and not remembered, remote=remote)
        if remote:
            try:
                require_remote_approval_context(value["remote_channel"])
            except ValueError:
                _invalid()
        if not decided and value["presenter_decision_proof_digest"] is not None:
            _invalid()
        # A long wait belongs only to the initial Web review and its unapproved
        # terminal states. No executable record inherits the longer interval.
        review = (
            value["schema_id"] == TOOL_OPERATION_APPROVAL_SCHEMA_ID
            and value["presenter_origin"] == "local.http"
            and state != "approved"
            and value["revision"] <= 2
        )
        limit = MAX_WEB_TOOL_REVIEW_SECONDS if review else MAX_OPERATION_APPROVAL_SECONDS
        if (_time(value["deadline"]) - _time(value["issued_at"])).total_seconds() > limit:
            _invalid()
        if delegated:
            require_correlation_id(value["delegation_allowance_id"])
            require_digest(value["delegation_allowance_digest"])
            if (
                state not in {"approved", "consumed", "expired", "invalidated"}
                or value["revision"] != (2 if state == "approved" else 3)
                or value["source_class"] != "typed_capability"
                or value["effect_class"] != "read_only"
            ):
                _invalid()
        if remembered:
            require_correlation_id(value["remembered_approval_id"])
            require_digest(value["remembered_approval_digest"])
            if (
                state not in {"approved", "consumed", "expired", "invalidated"}
                or value["revision"] != (2 if state == "approved" else 3)
                or type(value["remembered_approval_revision"]) is not int
                or value["remembered_approval_revision"] != 1
                or (
                    value["source_class"] != "typed_capability"
                    or value["authentication_class"] != "none"
                    or value["leaf_scope_schema_id"] != "agent.tool.execution.authority_scope.v1"
                    if value["schema_id"] == TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
                    else value["source_class"] != "remote_mcp"
                )
                or value["presenter_decision_proof_digest"] is not None
            ):
                _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(self.payload["schema_id"], self.payload)

    @property
    def delegated(self) -> bool:
        return self.payload["schema_id"] == TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID

    @property
    def remote(self) -> bool:
        return self.payload["schema_id"] == TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID

    @property
    def actor_id(self) -> str:
        if self.remote:
            return (
                "remote.channel:" + text_commitment(self.payload["remote_channel"]["route_id"])[7:]
            )
        return "local.node.operator"

    @property
    def remembered(self) -> bool:
        return self.payload["schema_id"] in {
            TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
        }

    @property
    def derived(self) -> bool:
        return self.delegated or self.remembered

    def require_context(
        self,
        *,
        bindings: SavedToolBindingSet,
        requirement: ToolLeafConsumerRequirement,
        agent_use: ToolUseAuthorityScope,
        model: ModelToolsAuthorityScope,
        leaf_scope_schema_id: str,
        leaf_scope_digest: str,
        canonical_request_digest: str,
    ) -> None:
        """Join independent host evidence without creating or changing a grant."""
        if (
            type(bindings) is not SavedToolBindingSet
            or type(requirement) is not ToolLeafConsumerRequirement
            or type(agent_use) is not ToolUseAuthorityScope
            or type(model) is not ModelToolsAuthorityScope
        ):
            _invalid()
        value = self.payload
        root = bindings.digest
        model.require_binding_set(bindings)
        model_context = model.payload["tool_context"]
        if any(
            item != root
            for item in (
                value["saved_profile_tool_binding_set_digest"],
                requirement.payload["saved_profile_tool_binding_set_digest"],
                agent_use.payload["saved_profile_tool_binding_set_digest"],
                model_context["saved_profile_tool_binding_set_digest"],
            )
        ):
            _invalid()
        matches = [
            item
            for item in bindings.bindings
            if item.digest == value["saved_profile_tool_binding_digest"]
        ]
        if len(matches) != 1:
            _invalid()
        binding = matches[0]
        if any(
            requirement.payload[key] != value[key]
            for key in (
                "job_id",
                "run_id",
                "worker_generation",
                "execution_profile",
                "saved_profile_tool_binding_digest",
            )
        ):
            _invalid()
        if any(
            requirement.payload[key] != binding.payload[key]
            for key in (
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "source_class",
            )
        ):
            _invalid()
        expected_use = ToolUseAuthorityScope.from_binding_set(
            execution_profile=value["execution_profile"],
            bindings=bindings,
            binding_id=binding.payload["binding_id"],
            agent_provider={
                "provider_id": requirement.payload["agent_provider_id"],
                "provider_plugin_id": requirement.payload["agent_provider_plugin_id"],
                "runtime_artifact_revision": requirement.payload["agent_runtime_artifact_revision"],
            },
        )
        if agent_use.payload != expected_use.payload:
            _invalid()
        for field, expected in (
            ("agent_use_scope_digest", agent_use.digest),
            ("leaf_consumer_requirement_digest", requirement.digest),
            ("leaf_scope_schema_id", leaf_scope_schema_id),
            ("leaf_scope_digest", require_digest(leaf_scope_digest)),
            ("canonical_request_digest", require_digest(canonical_request_digest)),
        ):
            if value[field] != expected:
                _invalid()
        if value["provider"] != {key: binding.payload[key] for key in _PROVIDER_FIELDS}:
            _invalid()
        if any(
            value[key] != binding.payload[key]
            for key in CONNECTION_COMMITMENT_FIELDS
            | {"source_class", "authentication_class", "endpoint_digest"}
        ):
            _invalid()
        if value["destination_model"] != {
            "provider_id": model.payload["provider"]["provider_id"],
            "provider_plugin_id": model.payload["provider"]["provider_plugin_id"],
            "model_id": model.payload["model"]["model_id"],
            "authority_scope_schema_id": model.schema_id,
            "authority_scope_digest": model.digest,
        }:
            _invalid()
        policy = binding.payload["effective_policy"]
        if (
            policy["operation_approval_class"]
            != ("run_delegated" if self.delegated else "per_operation")
            or value["effect_class"] != policy["effect_floor"]
            or value["data_egress_class"] != policy["data_egress_floor"]
        ):
            _invalid()

    def transition(
        self,
        target: str,
        *,
        expected_revision: int,
        now: str,
        presenter_decision_proof_digest: str | None = None,
    ) -> ToolOperationApproval:
        """Compute a candidate transition after host proof verification.

        The host must CAS this candidate against durable state. Consumption
        additionally commits budget, Move, pre-effect intent and seal atomically;
        calling this pure rule performs none of those operations.
        """
        value = self.payload
        if (
            type(expected_revision) is not int
            or expected_revision != value["revision"]
            or target not in _TRANSITIONS.get(value["state"], ())
        ):
            _invalid()
        instant = _time(now)
        if instant < _time(value["issued_at"]):
            _invalid()
        if target == "expired":
            if instant < _time(value["deadline"]):
                _invalid()
        elif target != "invalidated" and instant >= _time(value["deadline"]):
            _invalid()
        decision = target in ("approved", "denied")
        if not decision and presenter_decision_proof_digest is not None:
            _invalid()
        proof = (
            presenter_decision_proof_digest
            if decision
            else value["presenter_decision_proof_digest"]
        )
        # Historical approvals used one short interval for both steps. Preserve
        # their exact bytes. Only longer pending reviews need new execution bounds.
        interval = timedelta(seconds=MAX_OPERATION_APPROVAL_SECONDS)
        if target == "approved" and _time(value["deadline"]) - _time(value["issued_at"]) > interval:
            deadline = _time(value["deadline"])
            if deadline - instant > interval:
                deadline = instant + interval
            value = dict(value, issued_at=now, deadline=deadline.strftime("%Y-%m-%dT%H:%M:%SZ"))
        return ToolOperationApproval(
            dict(value)
            | {
                "state": target,
                "revision": expected_revision + 1,
                "presenter_decision_proof_digest": proof,
            }
        )

    def require_successor(self, replacement: ToolOperationApproval, *, now: str) -> None:
        """Reject commitment changes before the host performs the durable CAS."""
        if type(replacement) is not ToolOperationApproval:
            _invalid()
        target = replacement.payload["state"]
        proof = (
            replacement.payload["presenter_decision_proof_digest"]
            if target in ("approved", "denied")
            else None
        )
        expected = self.transition(
            target,
            expected_revision=self.payload["revision"],
            now=now,
            presenter_decision_proof_digest=proof,
        )
        if replacement.payload != expected.payload:
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ToolDelegationAllowance:
    """A finite exact request set, sealed by the presenter before Run creation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = _object(bounded_json_value(self.payload, maximum_bytes=16_384), _ALLOWANCE_FIELDS)
        _common(value, TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID)
        if value["effect_class"] != "read_only":
            _invalid()
        require_digest(value["destination_digest"])
        for field in ("request_commitments", "rendered_request_digests"):
            items = value[field]
            if not isinstance(items, Sequence):
                _invalid()
            if isinstance(items, str | bytes | Mapping) or not 1 <= len(items) <= MAX_TOOL_CALLS:
                _invalid()
            for item in items:
                require_digest(item)
        requests = value["request_commitments"]
        if len(set(requests)) != len(requests) or len(requests) != len(
            value["rendered_request_digests"]
        ):
            _invalid()
        if (
            type(value["maximum_call_count"]) is not int
            or not 1 <= value["maximum_call_count"] <= MAX_TOOL_CALLS
        ):
            _invalid()
        _presenter(value, decision_required=True)
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID, self.payload)

    def require_binding(self, bindings: SavedToolBindingSet, *, binding_id: str) -> None:
        if (
            type(bindings) is not SavedToolBindingSet
            or bindings.digest != self.payload["saved_profile_tool_binding_set_digest"]
        ):
            _invalid()
        matches = [item for item in bindings.bindings if item.payload["binding_id"] == binding_id]
        if len(matches) != 1:
            _invalid()
        binding = matches[0]
        policy = binding.payload["effective_policy"]
        if (
            binding.digest != self.payload["saved_profile_tool_binding_digest"]
            or binding.digest != self.payload["destination_digest"]
            or binding.payload["source_class"] != "typed_capability"
            or policy["operation_approval_class"] != "run_delegated"
            or policy["effect_floor"] != "read_only"
            or policy["data_egress_floor"] != self.payload["data_egress_class"]
        ):
            _invalid()

    def request_ordinal(self, commitment: str, *, now: str, consumed_call_count: int) -> int:
        require_digest(commitment)
        instant = _time(now)
        if (
            not _time(self.payload["issued_at"]) <= instant < _time(self.payload["deadline"])
            or type(consumed_call_count) is not int
            or not 0 <= consumed_call_count < self.payload["maximum_call_count"]
        ):
            _invalid()
        for ordinal, exact in enumerate(self.payload["request_commitments"], 1):
            if exact == commitment:
                return ordinal
        _invalid()


def _tool_approval_transition_fields(
    previous: ToolOperationApproval | None,
    replacement: ToolOperationApproval,
    *,
    transitioned_at: str,
) -> Mapping[str, Any]:
    """Derive complete fields after the same public successor validation."""
    if type(replacement) is not ToolOperationApproval:
        _invalid()
    _time(transitioned_at)
    if previous is None:
        if (
            replacement.payload["state"] != ("approved" if replacement.derived else "prepared")
            or transitioned_at != replacement.payload["issued_at"]
        ):
            _invalid()
    elif type(previous) is ToolOperationApproval:
        previous.require_successor(replacement, now=transitioned_at)
    else:
        _invalid()
    return {
        "schema_version": 1,
        "revision": replacement.payload["revision"],
        "approval_id": replacement.payload["approval_id"],
        "expected_revision": 0 if previous is None else previous.payload["revision"],
        "from_state": None if previous is None else previous.payload["state"],
        "to_state": replacement.payload["state"],
        "record_digest": replacement.digest,
        "record": replacement.payload,
        "run_id": replacement.payload["run_id"],
        "source_model_move_id": replacement.payload["source_model_move_id"],
        "transitioned_at": transitioned_at,
    }


def tool_approval_transition_fact(
    previous: ToolOperationApproval | None,
    replacement: ToolOperationApproval,
    *,
    transitioned_at: str,
) -> Mapping[str, Any]:
    """Complete replay metadata. The approval id is its subject brane id."""
    return bounded_json_value(
        _tool_approval_transition_fields(previous, replacement, transitioned_at=transitioned_at),
        maximum_bytes=32_768,
    )


def replay_tool_approval_transition(
    previous: ToolOperationApproval | None, fact: Any
) -> ToolOperationApproval:
    value = _object(bounded_json_value(fact, maximum_bytes=32_768), _EVENT_FIELDS)
    if (
        type(value["schema_version"]) is not int
        or type(value["revision"]) is not int
        or type(value["expected_revision"]) is not int
    ):
        _invalid()
    replacement = ToolOperationApproval(value["record"])
    # The incoming envelope already passed the complete bounded snapshot above.
    # Compare its exact derived fields without snapshotting and encoding that
    # same envelope again. Public successor/approval validation remains intact.
    expected = _tool_approval_transition_fields(
        previous, replacement, transitioned_at=value["transitioned_at"]
    )
    if value != expected:
        _invalid()
    return replacement
