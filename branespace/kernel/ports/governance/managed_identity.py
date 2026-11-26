from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord, validate_uuid
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedMembership,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

if TYPE_CHECKING:
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
    from branespace.kernel.ports.substrate.namespace import NamespaceStamp


@dataclass(frozen=True, slots=True)
class ManagedHumanSelectors:
    """Verified issuer/subject inputs, never a bearer or a membership verdict.

    The trusted authentication owner verifies the external proof before creating
    this value. Every fixed operation still requires current canonical membership,
    namespace, history and private-resource evidence inside its own transaction.
    """

    key: ExternalIdentityKey
    issued_at: int
    expires_at: int

    def __post_init__(self):
        if type(self.key) is not ExternalIdentityKey:
            raise ValueError("Managed identity selectors are invalid.")
        self.key.__post_init__()
        if (
            type(self.issued_at) is not int
            or type(self.expires_at) is not int
            or not 0 <= self.issued_at < self.expires_at
        ):
            raise ValueError("Managed proof lifetime is invalid.")


@dataclass(frozen=True, slots=True)
class ManagedConversationInspectionRequest:
    """One bounded metadata disclosure; no arbitrary operation or clock callback.

    A missing history means only the provider's original captured pin. An owner
    with neither pin rejects before acquiring a lease; it never adopts current
    database history to fill the omission.
    """

    expected_history: CoreHistoryAdmission | None
    namespace: NamespaceStamp
    human: ManagedHumanSelectors
    kind: Literal["profile", "get", "list"]
    conversation_id: str | None = None
    limit: int = 50
    include_archived: bool = False

    def __post_init__(self):
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.ports.substrate.namespace import NamespaceStamp

        if (
            self.expected_history is not None
            and type(self.expected_history) is not CoreHistoryAdmission
            or type(self.namespace) is not NamespaceStamp
            or type(self.human) is not ManagedHumanSelectors
        ):
            raise ValueError("Managed inspection requires exact coordinates.")
        self.namespace.__post_init__()
        self.human.__post_init__()
        if self.expected_history is not None:
            self.expected_history.__post_init__()
            self.expected_history.identity.__post_init__()
        if self.expected_history is not None and (
            self.namespace.store_id,
            self.namespace.history_id,
        ) != (self.expected_history.identity.store_id, self.expected_history.history_id):
            raise ValueError("Managed inspection coordinates differ.")
        if (
            type(self.kind) is not str
            or self.kind not in {"profile", "get", "list"}
            or type(self.limit) is not int
            or not 1 <= self.limit <= 100
            or type(self.include_archived) is not bool
        ):
            raise ValueError("Managed inspection selectors are invalid.")
        if self.kind == "get":
            if type(self.conversation_id) is not str:
                raise ValueError("Managed conversation selector is invalid.")
            validate_uuid("conversation_id", self.conversation_id)
        elif self.conversation_id is not None:
            raise ValueError("Managed inspection has an unrelated selector.")


@dataclass(frozen=True, slots=True)
class ManagedConversationInspection:
    """Detached facts from one completed operation, granting no later disclosure."""

    membership: ManagedMembership
    records: tuple[AgentSessionRecord, ...]

    def __post_init__(self):
        if (
            type(self.membership) is not ManagedMembership
            or type(self.records) is not tuple
            or len(self.records) > 100
            or any(type(value) is not AgentSessionRecord for value in self.records)
        ):
            raise ValueError("Managed inspection facts are invalid.")


class ManagedIdentityStore(Protocol):
    """All methods participate in the caller's coherent persistence session."""

    def get_binding(self, key: ExternalIdentityKey) -> ManagedMembership | None: ...

    def create_membership(
        self, membership: ManagedMembership, *, scope: TransactionScope
    ) -> None: ...

    def set_membership(
        self, membership: ManagedMembership, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...
