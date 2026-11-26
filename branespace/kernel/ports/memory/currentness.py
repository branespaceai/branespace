"""Fresh raw participant facts for the existing Observe and Recall owners.

A miss carries no facts and requires the owner's original coherent read. These
records never authorize a provider call or replace its live publication checks.
"""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
)
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
)


@dataclass(frozen=True, slots=True)
class MemoryParticipantFactsRequest:
    acquisition_id: str
    authority: RuntimeAuthorityRequest
    embedding_metadata_cursor: ProfilePreparationChangeCursor | None = None

    def __post_init__(self):
        if (
            type(self.acquisition_id) is not str
            or str(UUID(self.acquisition_id)) != self.acquisition_id
            or type(self.authority) is not RuntimeAuthorityRequest
        ):
            raise ValueError("Memory participant selectors are invalid.")
        self.authority.__post_init__()
        authority = self.authority
        if (
            not 1 <= len(authority.runtime_cursors) <= 2
            or len(authority.scoped_grants) != 1
            or authority.scoped_grants[0].capability_name not in {"memory.observe", "memory.recall"}
            or len(authority.settings_plugin_ids) > 1
            or authority.include_identity
            or authority.permission_request is not None
        ):
            raise ValueError("Memory participant authority selectors are invalid.")
        cursor = self.embedding_metadata_cursor
        if cursor is not None and (
            type(cursor) is not ProfilePreparationChangeCursor
            or len(authority.runtime_cursors) != 2
            or (cursor.store_id, cursor.history_id)
            != (self.history.identity.store_id, self.history.history_id)
            or type(cursor.sequence) is not int
            or not 0 <= cursor.sequence < 2**63
        ):
            raise ValueError("Memory metadata cursor belongs to another observation.")

    @property
    def history(self):
        return self.authority.history


@dataclass(frozen=True, slots=True)
class MemoryParticipantFacts:
    request: MemoryParticipantFactsRequest
    authority: RuntimeAuthorityFacts | None
    activation_facts: tuple[PluginActivationCurrentFacts, ...]
    metadata_changes: ProfilePreparationChanges | None
    needs_full_read: bool

    def __post_init__(self):
        if (
            type(self.request) is not MemoryParticipantFactsRequest
            or type(self.needs_full_read) is not bool
            or type(self.activation_facts) is not tuple
            or any(
                type(value) is not PluginActivationCurrentFacts for value in self.activation_facts
            )
        ):
            raise ValueError("Memory participant facts are invalid.")
        self.request.__post_init__()
        if self.needs_full_read:
            if (
                self.authority is not None
                or self.activation_facts
                or self.metadata_changes is not None
            ):
                raise ValueError("A Memory observation miss cannot carry payload.")
        elif (
            type(self.authority) is not RuntimeAuthorityFacts
            or self.authority.request != self.request.authority
            or (self.request.embedding_metadata_cursor is None) != (self.metadata_changes is None)
        ):
            raise ValueError("Memory participant facts changed their selectors.")


class MemoryCurrentnessStorageProvider(Protocol):
    def memory_participant_facts(
        self, request: MemoryParticipantFactsRequest
    ) -> MemoryParticipantFacts:
        """Acquire fresh raw participant facts without callbacks or a retained lease.

        A relevant or unproved frontier returns no payload and requires the
        existing complete read; it cannot advance the caller's authority.
        """
        ...

    def memory_pair_authority_facts(
        self, request: RuntimeAuthorityRequest
    ) -> RuntimeAuthorityFacts:
        """One coherent read of a published Memory pair's runtime and exact grants.

        One oldest runtime cursor covers the pair's published participants. No
        callback, permission decision or live native session escapes cleanup.
        """
        ...
