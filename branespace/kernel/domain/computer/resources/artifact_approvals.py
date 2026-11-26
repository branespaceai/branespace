"""Exact, one-use file-read and artifact-disclosure approval state.

Only commitments and Run identities are durable. The selected path and trusted
human rendering remain in live host custody. Neither stage implies the other.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionRequest,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
    tool_timestamp,
)

ARTIFACT_APPROVAL_SCHEMA_ID = "agent.run.computer_artifact_approval.v1"
FOLDER_READ_APPROVAL_SCHEMA_ID = "agent.run.computer_artifact_folder_read_approval.v1"
ARTIFACT_APPROVAL_BRANE_TYPE = "core.agent.computer_artifact_approval"
ARTIFACT_APPROVAL_EVENT_TYPE = "kernel.agent.computer_artifact.approval.transitioned"
ARTIFACT_APPROVAL_EVENT_SOURCE = "kernel.agent"
ARTIFACT_APPROVAL_LIFETIME_SECONDS = 300
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "approval_id",
        "challenge_id",
        "stage",
        "state",
        "revision",
        "job_id",
        "run_id",
        "worker_generation",
        "host_generation_id",
        "operation_id",
        "source_binding_digest",
        "canonical_request_digest",
        "trusted_rendering_digest",
        "presenter_session_id",
        "presenter_decision_proof_digest",
        "issued_at",
        "deadline",
        "nonce",
    }
)
_TRANSITIONS = {
    "prepared": {"approved", "denied", "expired", "invalidated"},
    "approved": {"consumed", "expired", "invalidated"},
}
_REVISIONS = {
    "prepared": {1},
    "approved": {2},
    "denied": {2},
    "consumed": {3},
    "expired": {2, 3},
    "invalidated": {2, 3},
}


class ComputerArtifactApprovalInvalid(ValueError):
    """Content-free rejection of a closed approval record or transition."""


def _invalid():
    raise ComputerArtifactApprovalInvalid("computer_artifact_approval_invalid")


def computer_artifact_read_digest(operation_id, source_binding_digest, path):
    require_correlation_id(operation_id)
    require_digest(source_binding_digest)
    request = ComputerArtifactAcquisitionRequest({"schema_version": 1, "path": path})
    return tool_value_digest(
        "agent.run.computer_artifact_read_request.v1",
        {
            "operation_id": operation_id,
            "source_binding_digest": source_binding_digest,
            "request": request.payload,
        },
    )


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactApproval:
    payload: Mapping[str, Any]

    def __post_init__(self):
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            derived = (
                isinstance(value, Mapping)
                and value.get("schema_id") == FOLDER_READ_APPROVAL_SCHEMA_ID
            )
            if (
                not isinstance(value, Mapping)
                or set(value) != (_FIELDS | {"folder_consent_event_id"} if derived else _FIELDS)
                or value["schema_id"]
                not in (ARTIFACT_APPROVAL_SCHEMA_ID, FOLDER_READ_APPROVAL_SCHEMA_ID)
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["stage"] not in {"read", "disclose"}
                or value["state"] not in _REVISIONS
                or type(value["revision"]) is not int
                or value["revision"] not in _REVISIONS[value["state"]]
            ):
                _invalid()
            for key in (
                "approval_id",
                "challenge_id",
                "job_id",
                "run_id",
                "worker_generation",
                "host_generation_id",
                "operation_id",
                "presenter_session_id",
                "nonce",
            ):
                require_correlation_id(value[key])
            for key in (
                "source_binding_digest",
                "canonical_request_digest",
                "trusted_rendering_digest",
            ):
                require_digest(value[key])
            if derived:
                require_correlation_id(value["folder_consent_event_id"])
                if value["stage"] != "read" or value["state"] == "denied":
                    _invalid()
            proof = value["presenter_decision_proof_digest"]
            if proof is not None:
                require_digest(proof)
            proof_required = (
                value["state"] in {"approved", "consumed", "denied"} or value["revision"] == 3
            )
            if (proof_required and not derived) != (proof is not None):
                _invalid()
            lifetime = (
                tool_timestamp(value["deadline"]) - tool_timestamp(value["issued_at"])
            ).total_seconds()
            if not 0 < lifetime <= ARTIFACT_APPROVAL_LIFETIME_SECONDS:
                _invalid()
        except ValueError, TypeError, KeyError:
            _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self):
        return tool_value_digest(self.payload["schema_id"], self.payload)

    def transition(self, state, *, now, presenter_decision_proof_digest=None):
        value = dict(self.payload)
        value.update(state=state, revision=value["revision"] + 1)
        if presenter_decision_proof_digest is not None:
            value["presenter_decision_proof_digest"] = presenter_decision_proof_digest
        result = type(self)(value)
        self.require_successor(result, now=now)
        return result

    def require_successor(self, replacement, *, now):
        if type(replacement) is not type(self):
            _invalid()
        before, after = self.payload, replacement.payload
        mutable = {"state", "revision", "presenter_decision_proof_digest"}
        if (
            after["state"] not in _TRANSITIONS.get(before["state"], ())
            or after["revision"] != before["revision"] + 1
            or set(before) != set(after)
            or any(before[key] != after[key] for key in before.keys() - mutable)
            or before["presenter_decision_proof_digest"] is not None
            and before["presenter_decision_proof_digest"]
            != after["presenter_decision_proof_digest"]
            or tool_timestamp(now) < tool_timestamp(before["issued_at"])
            or after["state"] in {"approved", "consumed", "denied"}
            and tool_timestamp(now) >= tool_timestamp(before["deadline"])
            or after["state"] == "expired"
            and tool_timestamp(now) < tool_timestamp(before["deadline"])
        ):
            _invalid()


def artifact_approval_fact(before, after, *, now):
    if before is None:
        if after.payload["state"] != "prepared" or now != after.payload["issued_at"]:
            _invalid()
    else:
        before.require_successor(after, now=now)
    return {
        "schema_version": 1,
        "approval_id": after.payload["approval_id"],
        "run_id": after.payload["run_id"],
        "record": dict(after.payload),
        "record_digest": after.digest,
        "previous_digest": None if before is None else before.digest,
        "transitioned_at": now,
    }


def replay_artifact_approval(before, fact):
    if not isinstance(fact, Mapping) or set(fact) != {
        "schema_version",
        "approval_id",
        "run_id",
        "record",
        "record_digest",
        "previous_digest",
        "transitioned_at",
    }:
        _invalid()
    if type(fact["schema_version"]) is not int or fact["schema_version"] != 1:
        _invalid()
    after = ComputerArtifactApproval(fact["record"])
    if dict(fact) != artifact_approval_fact(before, after, now=fact["transitioned_at"]):
        _invalid()
    return after
