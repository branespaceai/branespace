"""Closed captured steering intent, independent of native storage and execution."""

import json
from dataclasses import dataclass
from uuid import UUID

from branespace.kernel.domain.agents.sessions.pending_inputs import (
    MAX_STEERING_BYTES,
    PendingInputConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def _utf8_size(value):
    try:
        return len(value.encode("utf-8"))
    except UnicodeError:
        raise PendingInputConflict("Steering command text is not valid Unicode.") from None


@dataclass(frozen=True, slots=True)
class SteeringInputCommand:
    text: str
    surface_present: bool = False
    authority_scope: str | None = None
    shell_origin: str | None = None
    presenter_session_id: str | None = None

    def __post_init__(self):
        if (
            type(self.text) is not str
            or not self.text.strip()
            or "\0" in self.text
            or _utf8_size(self.text) > MAX_STEERING_BYTES
            or type(self.surface_present) is not bool
        ):
            raise PendingInputConflict("Steering command text or shape is invalid.")
        surface = (self.authority_scope, self.shell_origin, self.presenter_session_id)
        if all(value is None for value in surface):
            return
        if not self.surface_present or any(
            type(value) is not str or not value or "\0" in value for value in surface
        ):
            raise PendingInputConflict("Steering command surface is incomplete.")
        if _utf8_size(self.authority_scope) > 512 or _utf8_size(self.shell_origin) > 2048:
            raise PendingInputConflict("Steering command surface exceeds its bound.")
        try:
            if str(UUID(self.presenter_session_id)) != self.presenter_session_id:
                raise ValueError
        except ValueError:
            raise PendingInputConflict("Steering command presenter identity is invalid.") from None

    @classmethod
    def from_payload(cls, value):
        if (
            type(value) is not dict
            or not {"family", "submission"} <= set(value) <= {"family", "submission", "surface"}
            or value["family"] != "steer"
            or type(value["submission"]) is not dict
            or set(value["submission"]) != {"text"}
        ):
            raise PendingInputConflict("Steering command fields are invalid.")
        surface = value.get("surface", {})
        if type(surface) is not dict or set(surface) not in (
            set(),
            {"authority_scope", "shell_origin", "presenter_session_id"},
        ):
            raise PendingInputConflict("Steering command surface fields are invalid.")
        if surface and any(item is None for item in surface.values()):
            raise PendingInputConflict("Steering command surface is incomplete.")
        return cls(value["submission"]["text"], "surface" in value, **surface)

    @classmethod
    def from_bytes(cls, raw):
        if type(raw) is not bytes or not 1 <= len(raw) <= 131_072:
            raise PendingInputConflict("Steering command encoding exceeds its bound.")
        try:
            command = cls.from_payload(json.loads(raw))
            # Canonical equality also rejects duplicate keys and nonfinite JSON.
            if canonical_json_bytes(command.payload()) != raw:
                raise ValueError
            return command
        except ValueError, TypeError, UnicodeError, RecursionError:
            raise PendingInputConflict("Steering command encoding is invalid.") from None

    def payload(self):
        value = {"family": "steer", "submission": {"text": self.text}}
        if self.surface_present:
            value["surface"] = (
                {}
                if self.authority_scope is None
                else dict(
                    authority_scope=self.authority_scope,
                    shell_origin=self.shell_origin,
                    presenter_session_id=self.presenter_session_id,
                )
            )
        return value
