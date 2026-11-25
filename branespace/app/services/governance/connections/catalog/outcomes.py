"""Closed catalog command outcomes and passive owner-settlement observation."""

from dataclasses import dataclass, field

from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse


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
