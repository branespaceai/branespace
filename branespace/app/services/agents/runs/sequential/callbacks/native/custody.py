"""Exact provider custody and Run-scoped native image draft retention."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock

from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
    AgentSessionOperationWorkspaceError,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_MAX_COUNT,
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    ImageGenerationResponse,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.substrate.secrets import SecretVault

from .preparation import PreparedSequentialNativeTool


class SequentialImageDraftCustody:
    """Run-scoped image bytes claimable only after proven aggregate success."""

    __slots__ = (
        "_drafts",
        "_lock",
        "_output_workspace",
        "_reserved_names",
        "_state",
        "_workspace_required",
    )

    def __init__(
        self,
        *,
        output_workspace: AgentSessionOperationWorkspace | None = None,
        workspace_required: bool = False,
    ) -> None:
        if (
            output_workspace is not None
            and type(output_workspace) is not AgentSessionOperationWorkspace
        ) or type(workspace_required) is not bool:
            raise TypeError("generated image output workspace is invalid.")
        self._drafts: dict[str, AgentRunArtifactDraft] = {}
        self._reserved_names: set[str] = set()
        self._output_workspace = output_workspace
        self._workspace_required = workspace_required
        self._state = "open"
        self._lock = RLock()

    def reserve(self, display_name: str) -> bool:
        """Reserve one output name before a provider effect; duplicates fail closed."""

        with self._lock:
            workspace_budget = self._workspace_output_budget()
            workspace_names = None if workspace_budget is None else workspace_budget[0]
            workspace_bytes = None if workspace_budget is None else workspace_budget[1]
            retained_bytes = sum(len(draft.content) for draft in self._drafts.values())
            pending_reservations = len(self._reserved_names.difference(self._drafts))
            if (
                self._state != "open"
                or type(display_name) is not str
                or not display_name
                or workspace_names is None
                or workspace_bytes is None
                or display_name in workspace_names
                or display_name in self._reserved_names
                or len(workspace_names | self._reserved_names) >= AGENT_RUN_ARTIFACT_MAX_COUNT
                or workspace_bytes
                + retained_bytes
                + ((pending_reservations + 1) * IMAGE_GENERATE_MAX_CONTENT_BYTES)
                > AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES
            ):
                return False
            self._reserved_names.add(display_name)
            return True

    def _workspace_output_budget(self) -> tuple[set[str], int] | None:
        workspace = self._output_workspace
        if workspace is None:
            return None if self._workspace_required else (set(), 0)
        try:
            budget = workspace.inspect_output_budget()
        except AgentSessionOperationWorkspaceError:
            return None
        return set(budget.names), budget.aggregate_bytes

    def retain_reserved(self, response: ImageGenerationResponse) -> None:
        if type(response) is not ImageGenerationResponse:
            raise ValueError("generated image response is invalid.")
        with self._lock:
            name = response.display_name
            if self._state != "open" or name not in self._reserved_names or name in self._drafts:
                raise ValueError("generated image custody is not reserved.")
            draft = AgentRunArtifactDraft(
                position=len(self._drafts) + 1,
                display_name=name,
                media_type=response.media_type,
                content=response.content,
            )
            AgentRunNativeImageArtifactDrafts((*self._drafts.values(), draft))
            self._drafts[name] = draft

    def claim_after_success(self) -> AgentRunNativeImageArtifactDrafts:
        with self._lock:
            if self._state != "open":
                raise RuntimeError("generated image custody is already closed.")
            self._state = "claimed"
            return AgentRunNativeImageArtifactDrafts(tuple(self._drafts.values()))

    def discard(self) -> None:
        with self._lock:
            if self._state == "open":
                self._state = "discarded"
                self._drafts.clear()
                self._reserved_names.clear()


@dataclass(frozen=True, slots=True, repr=False)
class SequentialNativeToolEffectCustody:
    """Exact provider runtime and secret custody for one optional bound role."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    prepared: PreparedSequentialNativeTool = field(repr=False)
    vault: SecretVault | None = field(default=None, repr=False, compare=False)
    image_drafts: SequentialImageDraftCustody | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    remote: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        home = resolve_home(self.app_home)
        roots = _canonical_source_roots(self.plugin_source_roots)
        if self.remote is not None:
            from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

            if type(self.remote) is not _RemoteTurnAuthority or self.remote.home != home:
                raise ValueError("native remote custody unavailable")
            self.remote.require_current()
        if (
            type(self.mounted_runtime) is not MountedPluginRuntime
            or type(self.prepared) is not PreparedSequentialNativeTool
        ):
            raise ValueError("sequential native-tool effect custody is invalid.")
        capability_name = self.prepared.binding.payload["capability_name"]
        if (
            capability_name == IMAGE_GENERATE_CAPABILITY_NAME
            and type(self.image_drafts) is not SequentialImageDraftCustody
        ) or (capability_name == WEB_SEARCH_CAPABILITY_NAME and self.image_drafts is not None):
            raise ValueError("sequential native-tool effect custody role is invalid.")
        object.__setattr__(self, "app_home", home)
        object.__setattr__(self, "plugin_source_roots", roots)


def _canonical_source_roots(value: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError("native-tool source roots are invalid.")
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError("native-tool source roots are not unique.")
    return roots


__all__ = (
    "SequentialImageDraftCustody",
    "SequentialNativeToolEffectCustody",
)
