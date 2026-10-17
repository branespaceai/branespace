"""Exact router intent shares Agent controls without selecting a destination."""

from branespace.kernel.domain.agents.inputs.ordinary import command_kind
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict


class RoutingCommand(FunctionToolCommand):
    __slots__ = ()

    @classmethod
    def from_payload(cls, value):
        if command_kind(value) != "routing":
            raise PendingInputConflict("A routing command is required.")
        body = dict(value["submission"])
        if "router_profile_id" not in body or "preset_id" in body:
            raise PendingInputConflict("Routing command selection is invalid.")
        body["preset_id"] = body.pop("router_profile_id")
        return super().from_payload(value | {"family": "function_tools", "submission": body})

    def payload(self):
        value = super().payload()
        value["family"] = "routing"
        value["submission"]["router_profile_id"] = value["submission"].pop("preset_id")
        return value
