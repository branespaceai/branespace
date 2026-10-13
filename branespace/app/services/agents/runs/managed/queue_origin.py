"""Origin custody for one exact service-owned pending input; no queue mirror."""

from dataclasses import dataclass, field

from branespace.app.runtime.managed.queue import InputDetail
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .client import ManagedExecutionClient
from .contracts import managed_input_operation_id
from .custody import (
    LocalOriginCustodyUnavailable,
    _execute_assigned_turn,
    _request_digest,
)
from .local_send import PreparedOriginInvocation, _prepare_origin_invocation


@dataclass(frozen=True, repr=False)
class PreparedManagedInput:
    """Fresh in-process owner only. Existing local custody cannot recreate it."""

    prepared: PreparedOriginInvocation
    client: ManagedExecutionClient
    detail: InputDetail = field(repr=False)
    control_revision: int

    def _request(self):
        return {
            "queue_input": self.detail.model_dump(mode="json"),
            "control_revision": self.control_revision,
        }

    def promotion_payload(self):
        if self.prepared.custody.record.preparation.request_digest != _request_digest(
            self._request()
        ):
            raise LocalOriginCustodyUnavailable("Managed queue preparation changed.")
        registration = self.prepared.evidence_credential.registration
        attempt = registration.target.attempt
        return {
            "expected_revision": self.detail.input.revision,
            "expected_control_revision": self.control_revision,
            "node_id": self.client.node_id,
            "node_revision": self.client.node_revision,
            "origin_generation_id": attempt.origin_generation,
            "operation_id": attempt.operation_id,
            "attempt_id": attempt.attempt_id,
            "evidence_credential_id": registration.credential_id,
            "evidence_verifier_digest": registration.verifier_digest,
        }

    def node_authorization(self):
        """Called only by the human transport after exact public preflight."""
        self.prepared.guard()
        return self.client._bearer(self.prepared.node_credential)

    def observe_unknown(self):
        custody = self.prepared.custody
        if custody.record.assignment is None:
            custody.unknown("submission")
        elif custody.record.engine_entered:
            custody.unknown("engine_result")
        # An acknowledged assignment before Engine entry remains unresolved;
        # it is not an unknown submission and no model effect is invented.

    def finish(self, accepted, *, home, vault, mounted_runtime, plugin_source_roots):
        # Revalidate the sealed queue request before consuming the reply. The
        # assignment validator independently compares exact operation/node/scope
        # and exact submitted material, while Engine performs ordinary local policy checks.
        current = self.prepared.custody.record
        if (
            current.assignment is not None
            or current.engine_entered
            or current.unknown_phases
            or current.custody_state != "unresolved"
        ):
            raise LocalOriginCustodyUnavailable("Queued execution is already inspection-only.")
        self.promotion_payload()
        try:
            self.client.admit_assignment(
                accepted,
                text_blocks=self.detail.command.text_blocks,
                attachments=self.detail.command.attachment_selections(),
                attachment_recipient_digest=self.detail.command.attachment_recipient_digest,
            )
        except TransactionOutcomeUnknownError as error:
            try:
                self.observe_unknown()
            except Exception:
                error.add_note("Origin uncertainty recording is unconfirmed.")
            raise
        if accepted["duplicate"]:
            self.observe_unknown()
            raise LocalOriginCustodyUnavailable("Queued acceptance is inspection-only.")
        return _execute_assigned_turn(
            custody=self.prepared.custody,
            client=self.client,
            accepted=accepted,
            home=home,
            vault=vault,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            guard=self.prepared.guard,
        )


def prepare_managed_input(
    *,
    home,
    context,
    node_binding,
    detail,
    control_revision,
    enrollment_event_id,
    vault,
    storage_provider,
):
    """Prepare only after the exact human-session arm has admitted this handoff.

    The prompt is transient materialization of one authorized service object. The
    personal store retains only exact references, its digest and attempt custody.
    """
    if storage_provider is None:
        raise TypeError("Managed input preparation requires selected storage.")
    detail = InputDetail.model_validate(detail).model_copy(deep=True)
    item, capture = detail.input, detail.capture
    expected = node_binding.manifest.authority_scope
    if (
        item.state != "pending"
        or item.turn_id is not None
        or type(control_revision) is not int
        or control_revision < 1
        or item.node_id != node_binding.node_id
        or item.enrollment_event_id != enrollment_event_id
        or any(getattr(capture, key) != value for key, value in expected.payload().items())
        or expected.store_id != context.configuration.store_id
        or expected.history_id != context.configuration.history_id
        or expected.context_id != context.configuration.context_id
        or expected.principal_scope != context.remote_scope
        or ObjectId.from_bytes(canonical_json_bytes(detail.command.model_dump())).value
        != detail.command_object_id
    ):
        raise LocalOriginCustodyUnavailable("Managed queue head differs from this origin.")
    request = {"queue_input": detail.model_dump(mode="json"), "control_revision": control_revision}
    prepared = _prepare_origin_invocation(
        home=home,
        context=context,
        node_binding=node_binding,
        operation_id=managed_input_operation_id(item.input_id),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        request=request,
        vault=vault,
        storage_provider=storage_provider,
    )
    prepared.custody._claim_submission()
    client = ManagedExecutionClient(
        vault=vault,
        node_credential=prepared.node_credential,
        evidence_credential=prepared.evidence_credential,
        node_id=node_binding.node_id,
        node_revision=node_binding.node_revision,
        new_work_guard=prepared.guard,
        ca_file=context.configuration.service_ca_file,
        contextual=bool(detail.command.attachments),
    )
    return PreparedManagedInput(prepared, client, detail, control_revision)
