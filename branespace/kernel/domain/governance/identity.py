"""Stable local identity facts, independent of login and transport authority."""

from dataclasses import dataclass
from uuid import UUID

LOCAL_OPERATOR_BINDING = "local.node.operator"
PRINCIPAL_BRANE_TYPE = "kernel.identity.principal.v1"
PRIVATE_SPACE_BRANE_TYPE = "kernel.identity.private_space.v1"
PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE = "kernel.identity.owns_private_space.v1"
RESOURCE_OWNERSHIP_RELATION_TYPE = "kernel.identity.owns_resource.v1"
LOCAL_IDENTITY_EVENT_TYPE = "kernel.identity.local_initialized.v1"
IDENTITY_EVENT_SOURCE = "kernel.identity"


class LocalIdentityUnavailable(ValueError):
    """Identity facts are absent, inconsistent or unavailable; never replace them."""


class ResourceAuthorityError(ValueError):
    """The selected private authority has no consistent canonical facts."""


@dataclass(frozen=True, slots=True)
class PrincipalScope:
    """Trusted composition's selection context, never an authentication proof."""

    principal_id: str
    private_space_id: str

    def __post_init__(self) -> None:
        for value in (self.principal_id, self.private_space_id):
            try:
                valid = type(value) is str and str(UUID(value)) == value
            except ValueError, AttributeError:
                valid = False
            if not valid:
                raise ResourceAuthorityError("Private authority identity is invalid.")
        if self.principal_id == self.private_space_id:
            raise ResourceAuthorityError("Principal and private space must be distinct.")


@dataclass(frozen=True, slots=True)
class ResourceOwnership:
    resource_id: str
    principal_id: str
    private_space_id: str
    ownership_relation_id: str
    source_event_id: str

    def __post_init__(self) -> None:
        PrincipalScope(self.principal_id, self.private_space_id)
        identities = (
            self.resource_id,
            self.principal_id,
            self.private_space_id,
            self.ownership_relation_id,
            self.source_event_id,
        )
        for value in identities:
            try:
                valid = type(value) is str and str(UUID(value)) == value
            except ValueError, AttributeError:
                valid = False
            if not valid:
                raise ResourceAuthorityError("Resource ownership identity is invalid.")
        if len(set(identities)) != len(identities):
            raise ResourceAuthorityError("Resource ownership facts must be distinct.")


@dataclass(frozen=True, slots=True)
class LocalIdentity:
    principal_id: str
    private_space_id: str
    ownership_relation_id: str
    source_event_id: str

    def __post_init__(self) -> None:
        identities = (
            self.principal_id,
            self.private_space_id,
            self.ownership_relation_id,
            self.source_event_id,
        )
        for identity in identities:
            try:
                valid = type(identity) is str and str(UUID(identity)) == identity
            except ValueError, AttributeError:
                valid = False
            if not valid:
                raise LocalIdentityUnavailable("Local identity has an invalid durable identity.")
        if len(set(identities)) != len(identities):
            raise LocalIdentityUnavailable("Local identity facts must have distinct identities.")

    def event_payload(self) -> dict[str, str]:
        return {
            "local_binding": LOCAL_OPERATOR_BINDING,
            "principal_id": self.principal_id,
            "private_space_id": self.private_space_id,
            "ownership_relation_id": self.ownership_relation_id,
        }
