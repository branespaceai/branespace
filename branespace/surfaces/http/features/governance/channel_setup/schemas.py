from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

Identifier = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^\S+$")]


class ChannelSetupCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    action_id: Identifier
    presenter_session_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    operation: Literal[
        "inspect_native",
        "review_native_action",
        "review_inspect",
        "review_pair",
        "review_enable",
        "pause",
        "revoke",
        "review_test",
        "confirm",
    ]
    plugin_id: Identifier | None = None
    route_id: Identifier | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict)
