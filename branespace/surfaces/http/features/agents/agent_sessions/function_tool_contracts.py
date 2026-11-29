"""Fixed Web controls for one hosted, canonical function-tool conversation turn."""

from collections.abc import Mapping
from typing import Any, Protocol

from .contracts import AgentSessionTurnSubmissionProjection


class WorkspaceConversationUnavailable(RuntimeError):
    pass


class WorkspaceProfileUnavailable(RuntimeError):
    pass


class WorkspaceReviewStorageUnavailable(RuntimeError):
    """Core could not confirm storage of the sharing decision before turn submission."""


class AppHistoryReviewNeeded(RuntimeError):
    pass


class FunctionToolWebEndpointUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_web_control_unavailable")


class FunctionToolWebEndpointStorageBusy(FunctionToolWebEndpointUnavailable):
    """The destination's preparation timed out before it accepted this key."""


class FunctionToolWebEndpointOutcomeUnknown(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_web_control_outcome_unknown")


class FunctionToolWebEndpointConflict(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_web_control_conflict")


class FunctionToolWebEndpointToolsChanged(FunctionToolWebEndpointConflict):
    """The request was not accepted because the Profile's saved tools changed."""


class FunctionToolWebEndpoint(Protocol):
    def subscribe_observation(self, callback, **query): ...

    def remembered_consents(self, **query) -> Mapping[str, Any]: ...

    def revoke_remembered_consent(self, **command) -> Mapping[str, Any]: ...

    def open_workspace_conversation(self, **inputs) -> Mapping: ...

    def workspace_document(self, **inputs) -> Mapping: ...

    def require_surface(self, **surface) -> Mapping[str, str]: ...

    def submit(self, **command) -> AgentSessionTurnSubmissionProjection: ...

    def read_submission(self, **query) -> AgentSessionTurnSubmissionProjection | None: ...

    def initial(self, **query) -> Mapping[str, Any]: ...

    def decide_initial(self, **command) -> Mapping[str, Any]: ...

    def tool_session(self, **command) -> Mapping[str, Any]: ...

    def retire_tool_session(self, **command) -> Mapping[str, Any]: ...

    def tool_approval(self, **query) -> Mapping[str, Any]: ...

    def decide_tool(self, **command) -> Mapping[str, Any]: ...

    def artifact_approval(self, **query) -> Mapping[str, Any]: ...

    def decide_artifact(self, **command) -> Mapping[str, Any]: ...
