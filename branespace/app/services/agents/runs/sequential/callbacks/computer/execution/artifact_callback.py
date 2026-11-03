"""Acquire one reviewed snapshot, then separately admit exact model disclosure."""

from __future__ import annotations

import base64
import time
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalOutcomeUnknown,
    ComputerArtifactApprovalUnavailable,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    RunArtifactCustodyUnavailable,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS,
    ComputerArtifactAcquisitionRequest,
    ComputerArtifactAcquisitionResponse,
)
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    computer_artifact_read_digest,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    ComputerArtifactAcquisitionResult,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_MOVE_METADATA_SCHEMA_ID,
    ComputerArtifactAcquisitionMoveMetadata,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .artifact_facts import ComputerArtifactFacts
from .artifact_source import ComputerArtifactSourceUnavailable


class ComputerArtifactAcquisitionCallback:
    def __init__(self, *, source, approvals, model, live, lifecycle):
        self._source, self._approvals, self._model = source, approvals, model
        self._live, self._lifecycle = live, lifecycle
        self.custody = None
        self._facts = {}

    def require_current(self, scope, *, phase):
        self._live.read_current_boundary(scope, (), phase=phase)
        self._model._bound.require_current(phase)

    def require_acquisition(
        self, scope, operation_id, source_binding_digest, content_object_id, size_bytes, *, phase
    ):
        facts = self._facts.get(operation_id)
        if facts is None:
            raise SequentialMoveOutcomeUnknown("computer_artifact_receipt_unavailable")
        facts.require_acquired(
            scope,
            operation_id,
            source_binding_digest,
            content_object_id,
            size_bytes,
            storage_phase=phase,
        )

    def invoke(self, request):
        exact = ComputerArtifactAcquisitionRequest(request)
        operation_id = str(uuid4())
        operation = None
        facts = None
        try:
            maximum_bytes = self.custody.maximum_acquisition_bytes
            approval_id = self._approvals.review_read(operation_id=operation_id, path=exact.path)
            operation = self._source.prepare(operation_id)
            identity = self._model._bound.identity
            with self._model._storage.read("artifact_delegation") as phase:
                revision = self._live.require_callback_delegation_revision(
                    **{
                        key: getattr(identity, key)
                        for key in (
                            "run_id",
                            "delegation_id",
                            "delegation_scope_digest",
                            "binding_digest",
                            "worker_generation_id",
                        )
                    },
                    storage_phase=phase,
                )
            identity = replace(identity, delegation_revision_at_admission=revision)

            def admit_read(scope, *, phase):
                self.require_current(scope, phase=phase)
                self._approvals.consume_read(
                    scope,
                    phase=phase,
                    approval_id=approval_id,
                    operation_id=operation_id,
                    path=exact.path,
                )

            facts = ComputerArtifactFacts(
                storage=self._model._storage,
                ledger_for_phase=self._model._ledger,
                metadata=self._metadata(identity),
                identity=identity,
                source=self._source,
                operation_id=operation_id,
                request_commitment=computer_artifact_read_digest(
                    operation_id, self._source.binding_digest, exact.path
                ),
                approval_id=approval_id,
                maximum_bytes=maximum_bytes,
                admit_read=admit_read,
            )

            def execute_effect(*, move, intent):
                del move, intent
                # A refusal proven before dispatch is a known unavailable read.
                try:
                    with self._model._storage.read("artifact_pre_effect") as phase:
                        self.require_current(phase.scope, phase=phase)
                except TransactionOutcomeUnknownError:
                    raise
                except Exception:
                    operation.close_pre_effect()
                    return SequentialMoveEffect(
                        terminal_state=MoveState.COMPLETED,
                        value=ComputerArtifactAcquisitionResponse(
                            {"schema_version": 1, "outcome": "unavailable", "reason": "cancelled"}
                        ),
                    )
                response = operation.acquire(
                    request=exact,
                    maximum_bytes=maximum_bytes,
                    deadline_monotonic_ns=time.monotonic_ns()
                    + min(
                        COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS,
                        self._source._resource.provider_limits.deadline_milliseconds * 1_000_000,
                    ),
                    cancellation_requested=self._live._turn_cancellation_requested,
                )
                response.require_maximum_bytes(maximum_bytes)
                return SequentialMoveEffect(terminal_state=MoveState.COMPLETED, value=response)

            result = self._lifecycle.invoke_computer_artifact_acquisition(
                move_metadata=facts.metadata.payload,
                facts=facts,
                execute_effect=execute_effect,
            )
            if not operation._closed:
                operation.close_settled()
            if result.value.outcome != "acquired":
                return self._result("unavailable")
            self._facts[operation_id] = facts
            draft = result.value.payload["artifact"]
            artifact = self.custody.admit_acquired(
                content=base64.b64decode(draft["data_base64"], validate=True),
                display_name=draft["display_name"],
                media_type=draft["media_type"],
                acquisition_operation_id=operation_id,
                source_binding_digest=self._source.binding_digest,
            )
            disclosure = self._approvals.review_disclosure(artifact)
            self.custody.admit_disclosure(artifact.artifact_version_id, approval_id=disclosure)
            return self._result("admitted", artifact=artifact.worker_metadata())
        except ComputerArtifactApprovalOutcomeUnknown, TransactionOutcomeUnknownError:
            raise SequentialMoveOutcomeUnknown("computer_artifact_approval_unknown") from None
        except (
            ComputerArtifactApprovalUnavailable,
            ComputerArtifactSourceUnavailable,
            RunArtifactCustodyUnavailable,
        ):
            return self._result("unavailable")
        finally:
            if operation is not None and not operation._closed:
                if not operation._claimed:
                    operation.close_pre_effect()
                elif facts is not None and facts.settlement_acknowledged:
                    operation.close_settled()
                else:
                    operation.quarantine()

    def _metadata(self, identity):
        source = self._source.projection
        return ComputerArtifactAcquisitionMoveMetadata(
            {
                "schema_id": ACQUISITION_MOVE_METADATA_SCHEMA_ID,
                "schema_version": 1,
                **{
                    key: getattr(identity, key)
                    for key in (
                        "invocation_id",
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "execution_profile",
                        "binding_digest",
                        "authority_scope_schema_id",
                        "authority_scope_digest",
                        "delegation_id",
                        "delegation_scope_digest",
                        "delegation_revision_at_admission",
                    )
                },
                "move_role": "computer_artifact_acquisition",
                "role_binding_digest": self._source.binding_digest,
                "computer_provider_id": source["computer_provider_id"],
                "computer_provider_plugin_id": source["computer_provider_plugin_id"],
                "resource_reference": source["resource_reference"],
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        )

    @staticmethod
    def _result(state, *, artifact=None):
        payload = {"schema_version": 1, "state": state}
        if artifact is not None:
            payload["artifact"] = artifact
        return ComputerArtifactAcquisitionResult(payload).payload
