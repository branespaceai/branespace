"""Contextual user assessments. Interpretation belongs to their consumers."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass

FEEDBACK_EVENT_SOURCE = "kernel.feedback"
FEEDBACK_SET_EVENT_TYPE = "core.feedback.assessment.set"
FEEDBACK_BRANE_TYPE = "core.feedback.assessment"
CONTEXT_USEFULNESS = "context_usefulness"


def _identity(value: str) -> None:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 512
        or any(ord(character) < 32 for character in value)
    ):
        raise ValueError("feedback identity is invalid")


@dataclass(frozen=True, slots=True)
class FeedbackReference:
    authority_id: str
    brane_id: str
    version_id: str

    def __post_init__(self) -> None:
        for value in (self.authority_id, self.brane_id, self.version_id):
            _identity(value)


@dataclass(frozen=True, slots=True)
class FeedbackCommand:
    command_id: str
    actor_id: str
    context: FeedbackReference
    target: FeedbackReference
    kind: str
    direction: int
    strength: int
    expected_revision: int

    def __post_init__(self) -> None:
        if type(self.command_id) is not str or str(uuid.UUID(self.command_id)) != self.command_id:
            raise ValueError("feedback command identity is invalid")
        _identity(self.actor_id)
        _identity(self.kind)
        if (
            type(self.context) is not FeedbackReference
            or type(self.target) is not FeedbackReference
        ):
            raise ValueError("feedback references are invalid")
        if type(self.direction) is not int or self.direction not in (-1, 0, 1):
            raise ValueError("feedback direction is invalid")
        if type(self.strength) is not int or (
            self.strength not in ((0,) if self.direction == 0 else (1, 2, 3))
        ):
            raise ValueError("feedback strength is invalid")
        if type(self.expected_revision) is not int or not 0 <= self.expected_revision < 2**53 - 1:
            raise ValueError("feedback revision is invalid")

    @property
    def assessment_id(self) -> str:
        # Versions are observations, not new voting identities. Providers decide
        # whether a fact about an older target version still applies.
        key = json.dumps(
            [
                self.actor_id,
                self.context.authority_id,
                self.context.brane_id,
                self.target.authority_id,
                self.target.brane_id,
                self.kind,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "branespace:feedback:v1:" + key))

    def payload(self) -> dict:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict) -> FeedbackCommand:
        values = dict(payload)
        values["context"] = FeedbackReference(**values["context"])
        values["target"] = FeedbackReference(**values["target"])
        return cls(**values)


@dataclass(frozen=True, slots=True)
class FeedbackAssessment:
    assessment_id: str
    command: FeedbackCommand
    revision: int
    event_id: str
    event_sequence: int
    updated_at: str

    def __post_init__(self) -> None:
        if (
            type(self.command) is not FeedbackCommand
            or self.assessment_id != self.command.assessment_id
            or type(self.revision) is not int
            or self.revision != self.command.expected_revision + 1
            or type(self.event_sequence) is not int
            or self.event_sequence < 1
        ):
            raise ValueError("feedback assessment is invalid")
        _identity(self.event_id)
        _identity(self.updated_at)

    def payload(self) -> dict:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict) -> FeedbackAssessment:
        values = dict(payload)
        values["command"] = FeedbackCommand.from_payload(values["command"])
        return cls(**values)
