"""Host-verified classifier layout; protected routing data cannot be trimmed."""

from dataclasses import dataclass

from branespace.app.services.models.context.agent_layout import history_text
from branespace.app.services.models.context.sources import conversation_units
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.native_request import native_request_bytes


@dataclass(frozen=True, slots=True)
class RoutingContextLayout:
    owner: object
    units: tuple
    payload: object
    instructions: str
    protected: str

    @classmethod
    def capture(cls, *, source, request, layout, instructions, payload):
        if type(layout) is not tuple or layout != (request.history_handle, request.task_handle):
            raise ContextBudgetError(
                "routing layout must preserve both issued handles exactly once"
            )
        if source is None or source.context_owner is None:
            raise ContextBudgetError("routing context custody unavailable")
        data = {
            key: value
            for key, value in request.payload.items()
            if key not in {"history_handle", "task_handle", "schema_version"}
        }
        return cls(
            source.context_owner,
            conversation_units(source.messages, owner=source.context_owner),
            payload,
            instructions,
            native_request_bytes(data).decode("utf-8"),
        )

    def render(self, units, *, refresh=True):
        blocks = [{"type": "text", "text": self.instructions}]
        if units:
            blocks.append({"type": "text", "text": history_text(units, refresh=refresh)})
        blocks.append(
            {"type": "text", "text": "Authorized routing data (JSON):\n" + self.protected}
        )
        return {**self.payload, "input": blocks}
