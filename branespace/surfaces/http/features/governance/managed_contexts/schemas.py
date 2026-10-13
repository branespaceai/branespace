from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def canonical_uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Invalid identity.")
    return value


class _Exact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class ReviewRequest(_Exact):
    configuration: dict[str, str | None]


class StartRequest(_Exact):
    attempt_id: str
    action: Literal["join", "rejoin"]
    configuration_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    configuration: dict[str, str | None] | None = None
    context_id: str | None = None
    expected_revision: Annotated[int, Field(ge=1)] | None = None

    _attempt = field_validator("attempt_id")(canonical_uuid)

    @model_validator(mode="after")
    def exact_action(self):
        if self.action == "join":
            if (
                self.configuration is None
                or self.context_id is not None
                or self.expected_revision is not None
            ):
                raise ValueError("Invalid join request.")
        elif (
            self.configuration is not None
            or self.context_id is None
            or self.expected_revision is None
        ):
            raise ValueError("Invalid rejoin request.")
        else:
            canonical_uuid(self.context_id)
        return self


class LeaveRequest(_Exact):
    expected_revision: Annotated[int, Field(ge=1)]


class SessionStartRequest(LeaveRequest):
    attempt_id: str

    _attempt = field_validator("attempt_id")(canonical_uuid)


class EmptyRequest(_Exact):
    pass
