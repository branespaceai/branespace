"""Closed catalog command outcomes and passive owner-settlement observation."""

import math
from dataclasses import dataclass, field

from branespace.app.services.governance.connections.catalog.recipient_review import (
    recipient_review,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteClientBinding,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
from branespace.kernel.domain.tools.remote.client_selections import SavedRemoteClientSelection
from branespace.kernel.domain.tools.remote.operations import CATALOG_CALLER_PLUGIN_ID

SNAPSHOT_LIFETIME_SECONDS = 60


class RemoteCatalogDiscoveryUnavailable(RuntimeError):
    """A fixed diagnostic. No provider text, endpoint, or credentials are echoed."""


class RemoteCatalogObservationChanged(RemoteCatalogDiscoveryUnavailable):
    """Saved tools need review after their catalog or saved client selection changed."""


class RemoteCatalogReadinessExpired(RemoteCatalogDiscoveryUnavailable):
    """Saved catalog readiness is outside its original fixed validity window."""


class RemoteCatalogDiscoveryConflict(RemoteCatalogDiscoveryUnavailable):
    """The command key or exact reviewed choice/grant changed."""


class RemoteCatalogDiscoveryBusy(RemoteCatalogDiscoveryConflict):
    """Refused before credential or catalog work; observe the existing owner's exit only."""

    def __init__(self, settled):
        super().__init__("remote_catalog_discovery_busy")
        self._settled = settled

    def wait_for_owner(self, timeout):
        return self._settled.wait(timeout)


class RemoteCatalogReviewExpiredAfterRefresh(RemoteCatalogDiscoveryConflict):
    """Confirmed renewal completed, but no catalog operation was issued before review expiry."""


class RemoteCatalogDiscoveryOutcomeUnknown(RemoteCatalogDiscoveryUnavailable):
    """Only metadata inspection may follow an unconfirmed command completion."""


@dataclass(frozen=True, slots=True)
class CatalogDiscoveryResult:
    operation_id: str
    status: str
    dispatch_status: str
    diagnostic_code: str | None
    response: McpCatalogReadResponse | None = field(default=None, repr=False)
    expires_at_epoch_ms: int | None = None
    duplicate: bool = False
    accepted_count: int | None = None
    rejected_count: int | None = None
    operation_deadline_epoch_ms: int | None = None


CATALOG_CALLER = CATALOG_CALLER_PLUGIN_ID


CATALOG_CAPABILITY = "mcp.catalog.read"


class RemoteCatalogAuthorityUnavailable(RuntimeError):
    """Fixed diagnostic; provider errors and connection material are never echoed."""


class RemoteCatalogCallerUnavailable(RemoteCatalogAuthorityUnavailable):
    """A healthy runtime has no admitted activation of the required catalog caller."""


class RemoteCatalogAuthorityConflict(RemoteCatalogAuthorityUnavailable):
    """An exact selector, reviewed revision or command key changed."""


class RemoteCatalogClientSelectionRequired(RemoteCatalogAuthorityConflict):
    """Review the current source/client/connection choice before catalog authority."""


class RemoteCatalogOAuthReauthorizationRequired(RemoteCatalogAuthorityConflict):
    """A consumed OAuth ceremony no longer covers the current connection or source."""


class RemoteCatalogAuthorityOutcomeUnknown(RemoteCatalogAuthorityUnavailable):
    """An unconfirmed grant command must be inspected without replay."""


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantInspection:
    authority_requirement_id: str
    source_id: str
    client_id: str
    endpoint: str = field(repr=False)
    grant: ScopedPermissionGrant
    grant_status: str
    connection_id: str
    selection_revision: int
    grant_revision: int | None
    provider_id: str
    provider_plugin_id: str
    network_policy_class: str
    data_egress_class: str
    authentication_class: str
    recipient_review: dict | None
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantMutation:
    authority_requirement_id: str
    source_id: str
    connection_id: str
    action: str
    duplicate: bool


def _view(requirement, record, revision, now):
    return RemoteCatalogGrantInspection(
        requirement.identity,
        requirement.authority.payload["remote_source_id"],
        requirement.selection.client_binding.payload["client_id"],
        requirement.selection.endpoint_projection.payload["endpoint"],
        requirement.grant,
        "missing" if record is None else record.status.value,
        requirement.selection.connection_id,
        requirement.saved_selection.payload["revision"],
        revision,
        requirement.authority.payload["provider"]["provider_id"],
        requirement.authority.payload["provider"]["provider_plugin_id"],
        requirement.authority.payload["network_policy_class"],
        requirement.authority.payload["data_egress_class"],
        requirement.selection.endpoint_projection.payload["authentication_class"],
        recipient_review(requirement, revision),
        expires_in_seconds=max(0, math.ceil(requirement.deadline - now)),
    )


class RemoteToolClientSelectionOutcomeUnknown(RuntimeError):
    """Save/clear acknowledgement is uncertain; inspect without replay."""


@dataclass(frozen=True, slots=True, repr=False)
class RemoteClientSelectionMutation:
    selection: SavedRemoteClientSelection
    duplicate: bool


class RemoteToolClientOptionsUnavailable(RuntimeError):
    """Fixed remote selection diagnostic; no provider details are exposed."""


class RemoteToolClientOptionsConflict(RemoteToolClientOptionsUnavailable):
    """Refresh and explicitly select again from a current source/client snapshot."""


class RemoteToolClientSelectionRequired(RemoteToolClientOptionsConflict):
    """The saved source/client/connection choice needs explicit review and selection."""


@dataclass(frozen=True, slots=True)
class RemoteToolClientOption:
    option_id: str
    client_id: str
    public_name: str
    provider_plugin_id: str


@dataclass(frozen=True, slots=True)
class RemoteToolClientOptionsResult:
    remote_client_options_snapshot_id: str
    source_id: str
    connection_id: str
    source_public_name: str
    authentication_class: str
    options: tuple[RemoteToolClientOption, ...]
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS
    schema_id: str = "agent.tool.remote_client_options.v1"


@dataclass(frozen=True, slots=True, repr=False)
class RemoteToolClientSelection:
    """An explicitly selected metadata commitment. No handler, grant, or credential."""

    source_binding: AgentToolRemoteSourceBinding
    client_binding: AgentToolRemoteClientBinding
    endpoint_projection: AgentToolRemoteEndpointProjection
    connection_id: str
    connection_binding_digest: str
    connection_revision: int
    remote_client_options_snapshot_id: str
    option_id: str
