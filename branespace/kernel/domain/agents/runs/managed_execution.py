"""Closed attribution for one managed origin-node single-Move execution.

These values describe canonical admission; constructing them grants no authority.
Only the managed operation owner may establish the corresponding durable facts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any
from uuid import UUID

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.substrate.secrets import SecretRef

MANAGED_AGENT_RUN_INITIATOR_SCHEMA_ID = "agent.run.managed_initiator.v1"
MANAGED_AGENT_RUN_INITIATOR_KIND = "managed_principal"
MANAGED_AGENT_RUN_AUTHORITY_MODE = "enrolled_origin_node"
MANAGED_JOB_METADATA_SCHEMA_ID = "agent.run.managed_job_metadata.v1"
MANAGED_MODEL_INTENT_SCHEMA_ID = "agent.run.managed_model_inference_intent.v1"
MANAGED_FAILURE_CLOSURE_SCHEMA_ID = "agent.run.managed_failure_closure.v1"
MANAGED_COMMAND_ORIGIN = "managed.http"


@dataclass(frozen=True, slots=True)
class ManagedAgentRunOrigin:
    store_id: str
    history_id: str
    service_generation: int
    context_id: str
    principal_id: str
    private_space_id: str
    node_id: str
    origin_generation_id: str
    operation_id: str
    attempt_id: str
    turn_id: str

    def __post_init__(self):
        try:
            for item in fields(self):
                if item.name in {"service_generation", "context_id"}:
                    continue
                value = getattr(self, item.name)
                if type(value) is not str or str(UUID(value)) != value:
                    raise ValueError
            if type(self.service_generation) is not int or self.service_generation < 1:
                raise ValueError
            if (
                type(self.context_id) is not str
                or not 1 <= len(self.context_id) <= 255
                or self.context_id != self.context_id.strip()
                or any(
                    ord(character) < 32 or ord(character) == 127 for character in self.context_id
                )
            ):
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise AgentRunContractValidationError(
                "managed execution attribution is invalid."
            ) from None

    @classmethod
    def from_payload(cls, payload: Any) -> ManagedAgentRunOrigin:
        if not isinstance(payload, Mapping) or set(payload) != {item.name for item in fields(cls)}:
            raise AgentRunContractValidationError(
                "managed execution attribution fields are invalid."
            )
        return cls(**payload)

    def payload(self) -> dict[str, str | int]:
        return asdict(self)

    def require_operation(self, *, operation_id: str, execution_profile: str) -> None:
        if operation_id != self.operation_id or execution_profile not in (
            AGENT_RUN_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        ):
            raise AgentRunContractValidationError("managed execution operation or profile differs.")


ORIGIN_CUSTODY_BRANE_TYPE = "kernel.agent_run.origin_custody.v1"
ORIGIN_CUSTODY_CONTEXT_RELATION = "kernel.agent_run.context_has_origin_custody.v1"
ORIGIN_CUSTODY_PREPARED = "kernel.agent_run.origin_custody_prepared.v1"
ORIGIN_CUSTODY_CHANGED = "kernel.agent_run.origin_custody_changed.v1"
ORIGIN_CUSTODY_SOURCE = "kernel.agent_run.origin_custody"
ORIGIN_UNKNOWN_PHASES = frozenset({"submission", "model_start", "evidence", "engine_result"})


class OriginCustodyError(ValueError):
    """Bounded local attempt-custody validation or authority failure."""


def _custody_uuid(value):
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise OriginCustodyError("Origin custody identity is invalid.") from None


def _custody_digest(value):
    if (
        type(value) is not str
        or not value.startswith("sha256:")
        or len(value) != 71
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise OriginCustodyError("Origin custody digest is invalid.")


def _custody_revision(value):
    if type(value) is not int or value < 1:
        raise OriginCustodyError("Origin custody revision is invalid.")


def _closed(payload, names):
    if not isinstance(payload, Mapping) or set(payload) != set(names):
        raise OriginCustodyError("Origin custody fields are invalid.")


@dataclass(frozen=True, slots=True)
class OriginCredentialReference:
    credential_id: str
    verifier_digest: str = field(repr=False)
    secret_ref: SecretRef

    def __post_init__(self):
        _custody_uuid(self.credential_id)
        _custody_digest(
            "sha256:" + self.verifier_digest if type(self.verifier_digest) is str else None
        )
        if not isinstance(self.secret_ref, SecretRef):
            raise OriginCustodyError("Origin credential requires a vault reference.")

    def payload(self):
        return {
            "credential_id": self.credential_id,
            "verifier_digest": self.verifier_digest,
            "vault": {"secret_ref": str(self.secret_ref)},
        }

    @classmethod
    def from_payload(cls, payload):
        _closed(payload, ("credential_id", "verifier_digest", "vault"))
        return cls(
            payload["credential_id"],
            payload["verifier_digest"],
            SecretRef.from_settings_value(payload["vault"]),
        )


@dataclass(frozen=True, slots=True)
class OriginAttemptPreparation:
    context_id: str
    context_revision: int
    service_origin: str
    binding: PriorAttemptBinding
    new_work_credential: OriginCredentialReference
    evidence_credential: OriginCredentialReference
    request_digest: str

    def __post_init__(self):
        _custody_uuid(self.context_id)
        _custody_revision(self.context_revision)
        _custody_digest(self.request_digest)
        if not isinstance(self.binding, PriorAttemptBinding):
            raise OriginCustodyError("Origin attempt binding is invalid.")
        if (
            not isinstance(self.new_work_credential, OriginCredentialReference)
            or not isinstance(self.evidence_credential, OriginCredentialReference)
            or self.new_work_credential.credential_id == self.evidence_credential.credential_id
            or self.new_work_credential.verifier_digest == self.evidence_credential.verifier_digest
            or self.new_work_credential.secret_ref == self.evidence_credential.secret_ref
        ):
            raise OriginCustodyError("Origin purposes require independent credential custody.")
        # Full trust URL validation belongs to the exact immutable local context.
        if type(self.service_origin) is not str or not self.service_origin.startswith("https://"):
            raise OriginCustodyError("Origin service target is invalid.")

    def payload(self):
        return {
            "context_id": self.context_id,
            "context_revision": self.context_revision,
            "service_origin": self.service_origin,
            "binding": self.binding.payload(),
            "new_work": self.new_work_credential.payload(),
            "evidence": self.evidence_credential.payload(),
            "request_digest": self.request_digest,
        }

    @classmethod
    def from_payload(cls, payload):
        _closed(
            payload,
            (
                "context_id",
                "context_revision",
                "service_origin",
                "binding",
                "new_work",
                "evidence",
                "request_digest",
            ),
        )
        binding = payload["binding"]
        _closed(
            binding,
            (
                "store_id",
                "history_id",
                "context_id",
                "principal_id",
                "private_space_id",
                "node_id",
                "operation_id",
                "attempt_id",
                "origin_generation",
                "evidence_contract",
            ),
        )
        authority = NodeAuthorityScope(
            binding["store_id"],
            binding["history_id"],
            binding["context_id"],
            PrincipalScope(binding["principal_id"], binding["private_space_id"]),
        )
        return cls(
            payload["context_id"],
            payload["context_revision"],
            payload["service_origin"],
            PriorAttemptBinding(
                authority,
                binding["node_id"],
                binding["operation_id"],
                binding["attempt_id"],
                binding["origin_generation"],
                binding["evidence_contract"],
            ),
            OriginCredentialReference.from_payload(payload["new_work"]),
            OriginCredentialReference.from_payload(payload["evidence"]),
            payload["request_digest"],
        )


@dataclass(frozen=True, slots=True)
class OriginAttemptAssignment:
    origin: ManagedAgentRunOrigin
    job_id: str
    run_id: str
    move_id: str
    binding_digest: str
    agent_authority_scope_digest: str
    model_authority_scope_digest: str
    accepted_event_id: str
    accepted_event_sequence: int
    retained_authority_id: str
    retained_authority_revision: int

    def __post_init__(self):
        if not isinstance(self.origin, ManagedAgentRunOrigin):
            raise OriginCustodyError("Origin assignment attribution is invalid.")
        for value in (
            self.job_id,
            self.run_id,
            self.move_id,
            self.accepted_event_id,
            self.retained_authority_id,
        ):
            _custody_uuid(value)
        for value in (
            self.binding_digest,
            self.agent_authority_scope_digest,
            self.model_authority_scope_digest,
        ):
            _custody_digest(value)
        for value in (self.accepted_event_sequence, self.retained_authority_revision):
            _custody_revision(value)

    def payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, payload):
        _closed(payload, (item.name for item in fields(cls)))
        return cls(**{**payload, "origin": ManagedAgentRunOrigin.from_payload(payload["origin"])})


@dataclass(frozen=True, slots=True)
class OriginModelDispatchObservation:
    child_id: str
    intent_event_id: str
    intent_event_sequence: int
    started_event_id: str
    started_event_sequence: int
    retained_authority_id: str
    retained_authority_revision: int

    def __post_init__(self):
        for value in (
            self.child_id,
            self.intent_event_id,
            self.started_event_id,
            self.retained_authority_id,
        ):
            _custody_uuid(value)
        for value in (
            self.intent_event_sequence,
            self.started_event_sequence,
            self.retained_authority_revision,
        ):
            _custody_revision(value)
        if self.intent_event_sequence >= self.started_event_sequence:
            raise OriginCustodyError("Origin model dispatch causality is invalid.")

    def payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, payload):
        _closed(payload, (item.name for item in fields(cls)))
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class OriginAttemptCustody:
    custody_id: str
    context_relation_id: str
    local_principal_id: str
    preparation: OriginAttemptPreparation
    assignment: OriginAttemptAssignment | None
    dispatch: OriginModelDispatchObservation | None
    vault_confirmed: bool
    engine_entered: bool
    model_effect_entered: bool
    model_start_child_id: str | None
    unknown_phases: tuple[str, ...]
    custody_state: str
    revision: int
    prepared_event_id: str
    source_event_id: str

    def __post_init__(self):
        for value in (
            self.custody_id,
            self.context_relation_id,
            self.local_principal_id,
            self.prepared_event_id,
            self.source_event_id,
        ):
            _custody_uuid(value)
        _custody_revision(self.revision)
        if not isinstance(self.preparation, OriginAttemptPreparation):
            raise OriginCustodyError("Origin custody preparation is invalid.")
        if any(
            type(value) is not bool
            for value in (self.vault_confirmed, self.engine_entered, self.model_effect_entered)
        ):
            raise OriginCustodyError("Origin custody phase flags are invalid.")
        if (
            type(self.unknown_phases) is not tuple
            or any(type(phase) is not str for phase in self.unknown_phases)
            or self.unknown_phases != tuple(sorted(set(self.unknown_phases)))
            or not set(self.unknown_phases) <= ORIGIN_UNKNOWN_PHASES
            or type(self.custody_state) is not str
            or self.custody_state not in {"unresolved", "settled", "disposed"}
        ):
            raise OriginCustodyError("Origin custody state is invalid.")
        if self.model_start_child_id is not None:
            _custody_uuid(self.model_start_child_id)
        if self.assignment is not None:
            if not isinstance(self.assignment, OriginAttemptAssignment):
                raise OriginCustodyError("Origin assignment is invalid.")
            origin, binding = self.assignment.origin, self.preparation.binding
            if (
                origin.store_id,
                origin.history_id,
                origin.context_id,
                origin.principal_id,
                origin.private_space_id,
                origin.node_id,
                origin.operation_id,
                origin.attempt_id,
                origin.origin_generation_id,
            ) != (
                binding.authority_scope.store_id,
                binding.authority_scope.history_id,
                binding.authority_scope.context_id,
                binding.authority_scope.principal_scope.principal_id,
                binding.authority_scope.principal_scope.private_space_id,
                binding.node_id,
                binding.operation_id,
                binding.attempt_id,
                binding.origin_generation,
            ):
                raise OriginCustodyError("Origin assignment differs from prepared target.")
        if self.dispatch is not None and (
            not isinstance(self.dispatch, OriginModelDispatchObservation)
            or self.assignment is None
            or self.dispatch.child_id != self.model_start_child_id
            or self.dispatch.retained_authority_id != self.assignment.retained_authority_id
            or self.dispatch.retained_authority_revision
            != self.assignment.retained_authority_revision
        ):
            raise OriginCustodyError("Origin model dispatch differs from assigned attempt.")
        if (
            (self.engine_entered and (self.assignment is None or not self.vault_confirmed))
            or (self.model_start_child_id is not None and not self.engine_entered)
            or (self.model_effect_entered and self.dispatch is None)
        ):
            raise OriginCustodyError("Origin custody phase has no prerequisite.")

    def payload(self):
        return {
            "custody_id": self.custody_id,
            "context_relation_id": self.context_relation_id,
            "local_principal_id": self.local_principal_id,
            "preparation": self.preparation.payload(),
            "assignment": None if self.assignment is None else self.assignment.payload(),
            "dispatch": None if self.dispatch is None else self.dispatch.payload(),
            "vault_confirmed": self.vault_confirmed,
            "engine_entered": self.engine_entered,
            "model_effect_entered": self.model_effect_entered,
            "model_start_child_id": self.model_start_child_id,
            "unknown_phases": list(self.unknown_phases),
            "custody_state": self.custody_state,
            "revision": self.revision,
        }

    @classmethod
    def from_payload(cls, payload, *, prepared_event_id, source_event_id):
        _closed(
            payload,
            (
                item.name
                for item in fields(cls)
                if item.name not in {"prepared_event_id", "source_event_id"}
            ),
        )
        if not isinstance(payload["unknown_phases"], Sequence) or isinstance(
            payload["unknown_phases"], str | bytes
        ):
            raise OriginCustodyError("Origin unknown observations are invalid.")
        return cls(
            **{
                **payload,
                "preparation": OriginAttemptPreparation.from_payload(payload["preparation"]),
                "assignment": None
                if payload["assignment"] is None
                else OriginAttemptAssignment.from_payload(payload["assignment"]),
                "dispatch": None
                if payload["dispatch"] is None
                else OriginModelDispatchObservation.from_payload(payload["dispatch"]),
                "unknown_phases": tuple(payload["unknown_phases"]),
                "prepared_event_id": prepared_event_id,
                "source_event_id": source_event_id,
            }
        )


def require_origin_custody_transition(
    previous: OriginAttemptCustody, current: OriginAttemptCustody
):
    """Canonical local custody is monotonic; remote execution facts are never rewritten."""
    immutable = (
        "custody_id",
        "context_relation_id",
        "local_principal_id",
        "preparation",
        "prepared_event_id",
    )
    if (
        any(getattr(previous, key) != getattr(current, key) for key in immutable)
        or previous.custody_state != "unresolved"
        or current.revision != previous.revision + 1
        or any(
            getattr(previous, key) and not getattr(current, key)
            for key in ("vault_confirmed", "engine_entered", "model_effect_entered")
        )
        or not set(previous.unknown_phases) <= set(current.unknown_phases)
        or any(
            getattr(previous, key) is not None and getattr(previous, key) != getattr(current, key)
            for key in ("assignment", "dispatch", "model_start_child_id")
        )
    ):
        raise OriginCustodyError("Origin custody contradicts its retained history.")
