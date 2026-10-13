"""Closed managed application operations shared by composition and inbound surfaces.

These contracts carry requests and bounded failures, never identity proof or
execution authority. Authentication and exact-attempt admission remain owners.
"""

from typing import Protocol

MANAGED_EXECUTION_CONTRACT = "managed-origin-model-only.v1"
MANAGED_CONTEXTUAL_EXECUTION_CONTRACT = "managed-origin-contextual.v1"
MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES = 24 * 1024 * 1024
MANAGED_INPUT_CONTRACT = "managed-conversation-inputs.v1"
MANAGED_CONTEXTUAL_INPUT_CONTRACT = "managed-contextual-inputs.v1"
MANAGED_ARTIFACT_CONTRACT = "managed-artifacts.v1"


class ManagedEndpointError(RuntimeError):
    """Content-free endpoint failure with a closed public error vocabulary."""

    def __init__(self, code: str) -> None:
        if code not in {
            "authentication_required",
            "membership_required",
            "upgrade_required",
            "workspace_changed",
            "not_found",
            "invalid_request",
            "conflict",
            "outcome_unknown",
            "unavailable",
        }:
            raise ValueError("Unsupported managed endpoint error.")
        self.code = code
        super().__init__(code)


class ManagedExecutionEndpoint(Protocol):
    @property
    def contextual_available(self) -> bool: ...

    def check_contextual_body(self, **message) -> None: ...

    def node_proof(self, **message) -> dict: ...

    def submit(self, **message) -> dict: ...

    def begin_model(self, **message) -> dict: ...

    def model_evidence(self, **message) -> dict: ...

    def complete(self, **message) -> dict: ...


class ManagedInputEndpoint(Protocol):
    """Fresh human admission; enqueue/resume/promotion also prove the origin."""

    def list(self, **message) -> dict: ...

    def detail(self, **message) -> dict: ...

    def recipient(self, **message) -> dict: ...

    def enqueue(self, **message) -> dict: ...

    def edit(self, **message) -> dict: ...

    def reorder(self, **message) -> dict: ...

    def remove(self, **message) -> dict: ...

    def control(self, **message) -> dict: ...

    def promote(self, **message) -> dict: ...

    def hold(self, **message) -> dict: ...


class ManagedArtifactEndpoint(Protocol):
    """Current private admission for service-owned material, never execution authority."""

    def check_upload(self, **message) -> None: ...

    def import_artifact(self, **message) -> dict: ...

    def inspect_import(self, **message) -> dict: ...

    def read_content(self, **message) -> bytes: ...
