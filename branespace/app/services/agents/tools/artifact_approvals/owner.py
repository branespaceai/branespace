"""Run-thread custody for two independent, exact computer-artifact approvals."""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from threading import Event, current_thread
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.tools.execution.artifact_custody import AcquiredRunArtifact
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.artifact_proof import (
    ComputerArtifactPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
    WebShellPresenterVerificationUnavailableError,
)
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_LIFETIME_SECONDS,
    ARTIFACT_APPROVAL_SCHEMA_ID,
    FOLDER_READ_APPROVAL_SCHEMA_ID,
    ComputerArtifactApproval,
    computer_artifact_read_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
    require_identifier,
    tool_timestamp,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)


class ComputerArtifactApprovalUnavailable(RuntimeError):
    """No authority is supplied; no claim is made about a dispatched effect."""


class ComputerArtifactApprovalCancelled(ComputerArtifactApprovalUnavailable):
    """The owning turn has a confirmed cancellation request."""


class ComputerArtifactApprovalOutcomeUnknown(RuntimeError):
    """Approval persistence was not acknowledged and must not be repeated."""


class ComputerArtifactApprovalObservationUnavailable(RuntimeError):
    """No current observation is available; the original review deadline remains."""


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactApprovalReview:
    approval: ComputerArtifactApproval
    rendering: str


class ComputerArtifactApprovalOwner:
    """Private live Run owner. A recovered record alone can never resume a read."""

    def __init__(
        self,
        *,
        connection=None,
        transactions=None,
        storage,
        expected_history=None,
        job_id,
        run_id,
        worker_generation,
        challenge_id,
        host_generation_id,
        presenters,
        presenter_session_id,
        require_current,
        source_binding_digest,
        computer_label,
        destination_model,
        folder_presenter=None,
        utc_now=None,
        monotonic_now=time.monotonic,
    ):
        for value in (
            job_id,
            run_id,
            worker_generation,
            challenge_id,
            host_generation_id,
            presenter_session_id,
        ):
            require_correlation_id(value)
        require_digest(source_binding_digest)
        if type(presenters) is not InMemoryWebShellPresenterRegistry or not callable(
            require_current
        ):
            self._unavailable()
        model = bounded_json_value(destination_model, maximum_bytes=4096)
        if set(model) != {
            "provider_plugin_id",
            "provider_id",
            "model_id",
            "authority_scope_schema_id",
            "authority_scope_digest",
        }:
            self._unavailable()
        for key in ("provider_plugin_id", "provider_id", "authority_scope_schema_id"):
            require_identifier(model[key])
        bounded_text(model["model_id"], 255, minimum=1)
        require_digest(model["authority_scope_digest"])
        self._model = model
        self._computer_label = bounded_text(computer_label, 4096, minimum=1)
        if (
            connection is not None
            or transactions is not None
            or expected_history is None
            or type(storage) is not RunStorage
            or storage.history != expected_history
        ):
            self._unavailable()
        self._connection = connection
        self._storage, self._history = storage, expected_history
        self._job_id, self._run_id, self._worker_generation = job_id, run_id, worker_generation
        self._challenge_id, self._host_generation_id = challenge_id, host_generation_id
        self._source_binding_digest = source_binding_digest
        self._presenters, self._presenter_id = presenters, presenter_session_id
        self._presenter = presenters.resolve_tool_operation_session(
            job_id=job_id,
            presenter_session_id=presenter_session_id,
            preliminary=True,
        )
        if self._presenter is None or self._presenter.host_generation_id != host_generation_id:
            self._unavailable()
        self._require_current = require_current
        self._thread, self._closed = current_thread(), Event()
        self._utc_now = utc_now or (lambda: datetime.now(UTC))
        self._monotonic_now = monotonic_now
        self._pending = None
        self._acknowledged = {}
        self._deadlines = {}
        self._uncertain = False
        self._created = 0
        self._delivery = None
        self.folder_presenter = folder_presenter
        self._folder_reads = {}

    def review_read(self, *, operation_id, path):
        digest = computer_artifact_read_digest(operation_id, self._source_binding_digest, path)
        rendering = (
            "Read this exact file once on the selected computer?\n\n"
            f"Computer: {self._computer_label}\nPath: {path}\n"
            f"Exact computer and acquisition binding: {self._source_binding_digest}\n\n"
            "This reads a single file snapshot into Branespace. It does not authorize sending "
            "the file to a model. A separate review will identify the acquired bytes and model."
        )
        if self.folder_presenter is not None:
            consent = self.folder_presenter.folder_read_consent(path, self._source_binding_digest)
            if consent is not None:
                review = self.prepare(
                    stage="read",
                    operation_id=operation_id,
                    request_digest=digest,
                    rendering=rendering,
                    folder_read=(path, consent),
                )
                return review.approval.payload["approval_id"]
        return self._review("read", operation_id, digest, rendering)

    def review_disclosure(self, metadata):
        digest = self._disclosure_digest(metadata)
        rendering = (
            "Send this exact acquired file to the selected model for this Run?\n\n"
            f"File: {metadata.display_name}\nType: {metadata.media_type}\n"
            f"Bytes: {metadata.size_bytes}\nArtifact: {metadata.artifact_id}\n"
            f"Version: {metadata.artifact_version_id}\nSHA-256: {metadata.content_object_id}\n"
            f"Provider plugin: {self._model['provider_plugin_id']}\n"
            f"Provider: {self._model['provider_id']}\nModel: {self._model['model_id']}\n"
            f"Exact model scope: {self._model['authority_scope_digest']}\n\n"
            "The selected provider receives these file bytes as model input. Approval covers "
            "only this immutable version in this live Run; it does not authorize reading "
            "another file, replacing its bytes, or sending it to another model."
        )
        return self._review("disclose", metadata.acquisition_operation_id, digest, rendering)

    def _review(self, stage, operation_id, digest, rendering):
        self._check()
        if self._delivery is None:
            self._unavailable()
        return self._delivery.present(
            stage=stage,
            operation_id=operation_id,
            request_digest=digest,
            rendering=rendering,
        )

    def consume_read(self, scope, *, phase, approval_id, operation_id, path):
        digest = computer_artifact_read_digest(operation_id, self._source_binding_digest, path)
        if approval_id in self._folder_reads:
            self._require_folder_read(phase, path, self._folder_reads[approval_id])
        return self._consume(phase, scope, approval_id, "read", operation_id, digest, repeat=False)

    def _require_folder_read(self, phase, path, consent):
        self.folder_presenter.require_folder_read(
            phase.session,
            path,
            source=self._source_binding_digest,
            consent=consent,
            run_id=self._run_id,
            job_id=self._job_id,
            worker_generation=self._worker_generation,
        )

    def require_disclosure(self, scope, metadata, approval_id, *, phase):
        return self._consume(
            phase,
            scope,
            approval_id,
            "disclose",
            metadata.acquisition_operation_id,
            self._disclosure_digest(metadata),
            repeat=True,
        )

    def _disclosure_digest(self, metadata):
        if (
            type(metadata) is not AcquiredRunArtifact
            or metadata.source_binding_digest != self._source_binding_digest
        ):
            self._unavailable()
        return tool_value_digest(
            "agent.run.computer_artifact_disclosure_request.v1",
            {
                "artifact": asdict(metadata),
                "destination_model": self._model,
            },
        )

    def _consume(self, phase, scope, approval_id, stage, operation_id, digest, *, repeat):
        self._check()
        store = self._require_storage(phase, scope)
        self._require_current(scope, phase=phase)
        self._active(lambda: None)
        known = self._acknowledged.get(approval_id)
        record = store.get_by_id(approval_id)
        if (
            known is None
            or record is None
            or any(
                record.payload[key] != expected
                for key, expected in {
                    "stage": stage,
                    "operation_id": operation_id,
                    "canonical_request_digest": digest,
                    "job_id": self._job_id,
                    "run_id": self._run_id,
                    "worker_generation": self._worker_generation,
                    "source_binding_digest": self._source_binding_digest,
                }.items()
            )
        ):
            self._unavailable()
        if repeat and record.payload["state"] == "consumed":
            # The initial approval window governs admission. Each later release is
            # still fenced by live Run/model authority and exact immutable metadata.
            expected = known.transition("consumed", now=known.payload["issued_at"])
            if record.payload != expected.payload:
                self._unavailable()
            return record
        if record.payload != known.payload or record.payload["state"] != "approved":
            self._unavailable()
        if self._monotonic_now() >= self._deadlines[approval_id]:
            self._unavailable()
        now = self._now()
        return store.compare_and_set(
            scope=scope,
            expected=record,
            replacement=record.transition("consumed", now=now),
            now=now,
            actor_id=self._presenter.actor_id,
        )

    def prepare(self, *, stage, operation_id, request_digest, rendering, folder_read=None):
        self._check()
        if self._pending is not None or self._created >= 64:
            self._unavailable()
        rendering = bounded_text(rendering, 24_576, minimum=1)
        now = self._now()
        deadline = min(
            tool_timestamp(now) + timedelta(seconds=ARTIFACT_APPROVAL_LIFETIME_SECONDS),
            tool_timestamp(self._presenter.expires_at),
        )
        if deadline <= tool_timestamp(now):
            self._unavailable()
        record = ComputerArtifactApproval(
            {
                "schema_id": FOLDER_READ_APPROVAL_SCHEMA_ID
                if folder_read
                else ARTIFACT_APPROVAL_SCHEMA_ID,
                **({"folder_consent_event_id": folder_read[1].event.id} if folder_read else {}),
                "schema_version": 1,
                "approval_id": str(uuid4()),
                "challenge_id": self._challenge_id,
                "stage": stage,
                "state": "prepared",
                "revision": 1,
                "job_id": self._job_id,
                "run_id": self._run_id,
                "worker_generation": self._worker_generation,
                "host_generation_id": self._host_generation_id,
                "operation_id": operation_id,
                "source_binding_digest": self._source_binding_digest,
                "canonical_request_digest": request_digest,
                "trusted_rendering_digest": "sha256:"
                + hashlib.sha256(rendering.encode("utf-8")).hexdigest(),
                "presenter_session_id": self._presenter_id,
                "presenter_decision_proof_digest": None,
                "issued_at": now,
                "deadline": deadline.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "nonce": str(uuid4()),
            }
        )
        try:
            with self._storage.write("artifact_approval_prepare") as phase:
                scope = phase.scope
                store = self._require_storage(phase, scope)
                self._require_current(scope, phase=phase)
                self._active(lambda: None)
                store.create_prepared(
                    scope=scope, approval=record, actor_id=self._presenter.actor_id
                )
                if folder_read:
                    self._require_folder_read(phase, *folder_read)
                    record = store.compare_and_set(
                        scope=scope,
                        expected=record,
                        replacement=record.transition("approved", now=now),
                        now=now,
                        actor_id=self._presenter.actor_id,
                    )
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            self._closed.set()
            raise ComputerArtifactApprovalOutcomeUnknown(
                "computer_artifact_approval_outcome_unknown"
            ) from None
        self._created += 1
        if folder_read:
            self._acknowledged[record.payload["approval_id"]] = record
            self._folder_reads[record.payload["approval_id"]] = folder_read[1]
        else:
            self._pending = record
        self._deadline_monotonic = (
            self._monotonic_now() + (deadline - tool_timestamp(now)).total_seconds()
        )
        self._deadlines[record.payload["approval_id"]] = self._deadline_monotonic
        return ComputerArtifactApprovalReview(record, rendering)

    def decide(self, proof):
        self._check()
        if type(proof) is not ComputerArtifactPresenterProof or self._pending is None:
            raise WebShellPresenterProofRejectedError("computer_artifact_proof_rejected")
        record = self.refresh()
        if record.payload["state"] != "prepared":
            return record
        try:
            with self._storage.write("artifact_approval_decide") as phase:
                scope = phase.scope
                store = self._require_storage(phase, scope)
                self._require_current(scope, phase=phase)
                result = self._presenters.apply_verified_computer_artifact_proof(
                    proof=proof,
                    approval=record,
                    host_generation_id=self._host_generation_id,
                    approval_cas=lambda before, after, now: store.compare_and_set(
                        scope=scope,
                        expected=before,
                        replacement=after,
                        now=now,
                        actor_id=self._presenter.actor_id,
                    ),
                )
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            self._closed.set()
            raise ComputerArtifactApprovalOutcomeUnknown(
                "computer_artifact_approval_outcome_unknown"
            ) from None
        self._pending = None
        if result.payload["state"] == "approved":
            self._acknowledged[result.payload["approval_id"]] = result
        return result

    def refresh(self):
        self._check()
        record = self._pending
        if record is None:
            self._unavailable()
        try:
            with self._storage.read("artifact_approval_refresh") as phase:
                scope = phase.scope
                store = self._require_storage(phase, scope)
                self._require_current(scope, phase=phase)
                self._active(lambda: None, for_review=True)
                current = store.get_by_id(record.payload["approval_id"])
        except ComputerArtifactApprovalCancelled:
            return self.invalidate_pending(cancellation=True)
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            self._closed.set()
            raise ComputerArtifactApprovalOutcomeUnknown(
                "computer_artifact_approval_outcome_unknown"
            ) from None
        except (
            ComputerArtifactApprovalUnavailable,
            ValueError,
            TypeError,
        ) as error:
            report_run_failure(
                challenge_id=self._challenge_id, stage="artifact_approval", error=error
            )
            return self.invalidate_pending()
        except (
            WebShellPresenterVerificationUnavailableError,
            CoreStorageUnavailable,
            TransactionScopeError,
        ):
            self._observation_unavailable(record)
        except Exception:
            self._observation_unavailable(record)
        if current != record:
            self._pending = None
            self._closed.set()
            self._unavailable()
        if expiry := self._expiry(record):
            return self.invalidate_pending(expiry)
        return record

    def _expiry(self, record):
        if tool_timestamp(self._now()) >= tool_timestamp(record.payload["deadline"]):
            return "expired"
        if self._monotonic_now() >= self._deadline_monotonic:
            return "invalidated"
        return None

    def _observation_unavailable(self, record):
        if self._expiry(record):
            self._closed.set()
            self._unavailable()
        raise ComputerArtifactApprovalObservationUnavailable(
            "computer_artifact_observation_unavailable"
        ) from None

    def invalidate_pending(self, state="invalidated", *, cancellation=False):
        if current_thread() is not self._thread or self._pending is None:
            self._unavailable()
        record = self._pending
        operation = (
            "cancellation.invalidate_file_review"
            if cancellation
            else "artifact_approval_invalidate_pending"
        )
        try:
            with self._storage.write(operation) as phase:
                scope = phase.scope
                store = self._require_storage(phase, scope)
                now = self._now()
                result = store.compare_and_set(
                    scope=scope,
                    expected=record,
                    replacement=record.transition(state, now=now),
                    now=now,
                    actor_id=self._presenter.actor_id,
                )
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            self._closed.set()
            raise ComputerArtifactApprovalOutcomeUnknown(
                "computer_artifact_approval_outcome_unknown"
            ) from None
        self._pending = None
        return result

    def _active(self, operation, *, for_review=False, preliminary=False):
        try:
            return self._presenters.run_while_tool_operation_session_active(
                job_id=self._job_id,
                binding=self._presenter,
                operation=operation,
                for_review=for_review,
                preliminary=preliminary,
            )
        except WebShellPresenterUnavailableError:
            self._unavailable()

    def _require_storage(self, phase, scope):
        self._storage.require_phase(phase, scope=scope)
        return phase.session.artifact_approvals

    def _now(self):
        return self._utc_now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _check(self):
        if self._closed.is_set() or current_thread() is not self._thread:
            self._unavailable()

    def close(self):
        self._closed.set()
        if self._delivery is not None:
            self._delivery.close()

    @staticmethod
    def _unavailable():
        raise ComputerArtifactApprovalUnavailable("computer_artifact_approval_unavailable")
