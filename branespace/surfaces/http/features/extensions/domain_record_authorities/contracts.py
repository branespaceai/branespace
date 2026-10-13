from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class DomainRecordAuthorityEndpointError(RuntimeError):
    pass


class DomainRecordAuthorityEndpointNotFound(DomainRecordAuthorityEndpointError):
    pass


class DomainRecordAuthorityEndpointRejected(DomainRecordAuthorityEndpointError):
    pass


class DomainRecordAuthorityEndpointConflict(DomainRecordAuthorityEndpointError):
    pass


class DomainRecordAuthorityEndpointUnavailable(DomainRecordAuthorityEndpointError):
    pass


class DomainRecordAuthorityEndpointOutcomeUnknown(DomainRecordAuthorityEndpointUnavailable):
    """Selection may have committed; inspect before attempting another change."""


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityModeProjection:
    mode_id: str
    kind: str
    selected: bool
    ready: bool
    blocker_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityProjection:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    settings_revision: str | None
    selected_mode_id: str
    record_type_ids: tuple[str, ...]
    disclosure_codes: tuple[str, ...]
    modes: tuple[DomainRecordAuthorityModeProjection, ...]
    authority_scope_digest: str | None = None


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityListProjection:
    authorities: tuple[DomainRecordAuthorityProjection, ...]


class DomainRecordAuthorityEndpoint(Protocol):
    def list_authorities(self) -> DomainRecordAuthorityListProjection: ...

    def inspect(self, *, plugin_id: str) -> DomainRecordAuthorityProjection: ...

    def select_external(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
        mode_id: str,
        authorize_exact_scope: bool,
    ) -> DomainRecordAuthorityProjection: ...

    def select_local(
        self,
        *,
        plugin_id: str,
        expected_settings_revision: str | None,
    ) -> DomainRecordAuthorityProjection: ...


__all__ = tuple(name for name in globals() if name.startswith("DomainRecordAuthority"))
