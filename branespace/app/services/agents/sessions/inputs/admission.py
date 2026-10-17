"""An exact local queue handoff, confined to trusted application composition."""

from collections.abc import Callable
from dataclasses import dataclass, field

from branespace.kernel.domain.agents.inputs.ordinary import selected_text_command
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)


@dataclass(frozen=True, slots=True)
class PersonalPendingInputAdmission:
    """Expected intent and live presenter callback, never standalone authority."""

    execution: object = field(repr=False, compare=False)
    record: PendingInput
    require_presenter: Callable[[], object] = field(repr=False, compare=False)

    def require(
        self,
        service,
        context,
        *,
        session_id,
        preset_id,
        preset_revision,
        model_id,
        text_blocks,
        authority_scope,
        idempotency_key,
        origin,
        attachments,
        attachment_egress_confirmed,
    ):
        if (
            self.execution is not service._execution
            or self.record.session_id != session_id
            or origin != "local.http"
            or idempotency_key != "pending-input-" + self.record.input_id
            or attachments
            or attachment_egress_confirmed
        ):
            raise PendingInputConflict("Pending input admission differs from its owner.")
        # Recheck in-memory presenter liveness after acquiring the writer. This
        # callback performs no provider, network or database work.
        verified = self.require_presenter()
        store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
        record = store.require_claim(self.record)
        command = store.command(record)
        captured = command["submission"]
        if (
            not selected_text_command(command)
            or captured.get("preset_id") != preset_id
            or captured.get("preset_revision") != preset_revision
            or captured.get("model_id") != model_id
            or captured.get("goal") != [{"type": "text", "text": text} for text in text_blocks]
            or command["surface"].get("authority_scope") != authority_scope
            or any(
                command["surface"].get(key) != verified.get(key)
                for key in ("authority_scope", "shell_origin")
            )
        ):
            raise PendingInputConflict("Pending input admission differs from its captured intent.")
        return store, record
