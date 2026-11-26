"""Closed host facts for one already-sealed projection operation.

These records describe current dependencies, not permission decisions. Database
callbacks and prepared-operation revalidation consume the same exact facts.
"""

from dataclasses import dataclass
from types import NotImplementedType
from typing import TYPE_CHECKING, Literal, Protocol

from branespace.kernel.domain.extensions.runtime import Job
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

if TYPE_CHECKING:
    from branespace.kernel.ports.relevance.planning_current import (
        ProjectionPlanningCurrentRequest,
        ProjectionPlanningFixedFacts,
    )


@dataclass(frozen=True, slots=True)
class ProjectionTextMaterialRequest:
    """Exact live text sources; deletion/image/record authority uses its own reader."""

    principal: PrincipalScope
    message_ids: tuple[str, ...]

    def __post_init__(self):
        from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid

        if (
            type(self.principal) is not PrincipalScope
            or type(self.message_ids) is not tuple
            or not 1 <= len(self.message_ids) <= 64
            or tuple(sorted(set(self.message_ids))) != self.message_ids
        ):
            raise ValueError("Projection text material selectors are invalid.")
        self.principal.__post_init__()
        for identity in self.message_ids:
            validate_uuid("message_id", identity)


@dataclass(frozen=True, slots=True)
class ProjectionTextMaterialFact:
    """Raw source/ownership facts, with no permission decision or payload."""

    message_id: str
    conversation_id: str | None
    ownership: ResourceOwnership | None
    eligible: bool | None

    def __post_init__(self):
        from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid

        validate_uuid("message_id", self.message_id)
        if self.conversation_id is not None:
            validate_uuid("conversation_id", self.conversation_id)
        if (
            self.conversation_id is None
            and self.eligible is not None
            or self.conversation_id is not None
            and type(self.eligible) is not bool
        ):
            raise ValueError("Projection text material eligibility is inconsistent.")
        if self.ownership is not None and (
            type(self.ownership) is not ResourceOwnership
            or self.ownership.resource_id != self.conversation_id
        ):
            raise ValueError("Projection text material ownership is inconsistent.")


@dataclass(frozen=True, slots=True)
class ProjectionOperationCurrentRequest:
    record: RelevanceHostProjectionCoordinationRecord
    mode: Literal["execute", "recover_receipt", "abandon_generation"]
    grant: ScopedPermissionGrant | None = None
    material: ProjectionTextMaterialRequest | None = None

    def __post_init__(self):
        if (
            type(self.record) is not RelevanceHostProjectionCoordinationRecord
            or self.record.inflight_operation is None
            or self.mode not in ("execute", "recover_receipt", "abandon_generation")
            or (self.mode == "execute" and type(self.grant) is not ScopedPermissionGrant)
            or (self.mode != "execute" and self.grant is not None)
        ):
            raise ValueError("Projection operation selectors are unavailable.")
        if self.mode == "execute" and self.grant != relevance_host_projection_maintenance_grant(
            authority_scope_digest=self.record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
        ):
            raise ValueError("Projection operation grant does not match its sealed Job.")
        if self.material is not None:
            from branespace.kernel.domain.relevance.message_source import (
                MESSAGE_SOURCE_AUTHORITY_ID,
                MESSAGE_SOURCE_CORPUS_ID,
                MESSAGE_SOURCE_PLUGIN_ID,
            )

            payload = self.record.authorization.payload
            if (
                type(self.material) is not ProjectionTextMaterialRequest
                or self.mode != "execute"
                or tuple(
                    payload[name]
                    for name in (
                        "source_authority_id",
                        "source_corpus_id",
                        "source_plugin_id",
                    )
                )
                != (
                    MESSAGE_SOURCE_AUTHORITY_ID,
                    MESSAGE_SOURCE_CORPUS_ID,
                    MESSAGE_SOURCE_PLUGIN_ID,
                )
            ):
                raise ValueError("Projection text material belongs to another source.")
            self.material.__post_init__()


@dataclass(frozen=True, slots=True)
class ProjectionOperationCurrentFacts:
    identity: LocalIdentity | None
    durable: RelevanceHostProjectionCoordinationRecord | None
    frozen: RelevanceHostProjectionCoordinationRecord | None
    job: Job | None
    grant: ScopedPermissionGrantRecord | None
    grant_revision: int | None
    abandoned: Event | None
    material: tuple[ProjectionTextMaterialFact, ...] | None = None

    def __post_init__(self):
        for value, kind in (
            (self.identity, LocalIdentity),
            (self.durable, RelevanceHostProjectionCoordinationRecord),
            (self.frozen, RelevanceHostProjectionCoordinationRecord),
            (self.job, Job),
            (self.grant, ScopedPermissionGrantRecord),
            (self.abandoned, Event),
        ):
            if value is not None and type(value) is not kind:
                raise ValueError("Projection current evidence has an invalid record type.")
        if (self.grant is None and self.grant_revision is not None) or (
            self.grant is not None
            and (type(self.grant_revision) is not int or self.grant_revision < 1)
        ):
            raise ValueError("Projection grant has no exact canonical occurrence.")
        if self.material is not None and (
            type(self.material) is not tuple
            or not 1 <= len(self.material) <= 64
            or any(type(value) is not ProjectionTextMaterialFact for value in self.material)
            or tuple(sorted({value.message_id for value in self.material}))
            != tuple(value.message_id for value in self.material)
        ):
            raise ValueError("Projection text material evidence is invalid.")


class ProjectionOperationObservation(Protocol):
    request: ProjectionOperationCurrentRequest

    def read(self) -> ProjectionOperationCurrentFacts:
        """Read detached facts only while their exact native phase remains active."""
        ...

    def refresh(self) -> ProjectionOperationCurrentFacts:
        """Reacquire the complete bounded dependency bundle at a real boundary."""
        ...

    def planning_facts(
        self,
        request: ProjectionPlanningCurrentRequest,
    ) -> ProjectionPlanningFixedFacts | NotImplementedType:
        """Optional fixed raw planning inputs in this original live read phase.

        NotImplemented retains ordinary readers before any composite acquisition.
        No source rows, callback, authority verdict or new observation lifetime
        is included; original scope, confirmation and cleanup remain required.
        """
        return NotImplemented

    def unchanged(self) -> bool:
        """True only after independent confirmation and physical read cleanup."""
        ...
