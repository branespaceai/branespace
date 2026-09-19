from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
    get_plugin_settings,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    DomainRecordAuthorityValidationError,
    selected_domain_record_authority_mode_id,
)

from .catalog import ActivatedDomainRecordType


class DomainRecordAuthorityUnavailable(RuntimeError):
    """Raised when the selected authority cannot be proven current."""


@dataclass(frozen=True, slots=True)
class ResolvedDomainRecordAuthority:
    mode: DomainRecordAuthorityModeDeclaration
    settings_revision: str | None

    @property
    def is_core_local(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.CORE_LOCAL

    @property
    def is_plugin_local(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER

    @property
    def is_external(self) -> bool:
        return self.mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER

    @property
    def is_local(self) -> bool:
        return self.is_core_local or self.is_plugin_local


def resolve_domain_record_authority(
    *,
    app_home: Path,
    activated: ActivatedDomainRecordType,
) -> ResolvedDomainRecordAuthority:
    declaration = activated.authority
    if declaration is None:
        return ResolvedDomainRecordAuthority(
            mode=DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            settings_revision=None,
        )

    default_mode = _mode(declaration.modes, declaration.default_mode)
    try:
        inspected = get_plugin_settings(
            home=app_home,
            plugin_id=activated.declaring_plugin_id,
        )
    except PluginSettingsNotFoundError:
        return ResolvedDomainRecordAuthority(
            mode=default_mode,
            settings_revision=None,
        )
    except PluginSettingsQueryError as exc:
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority settings are unavailable."
        ) from exc

    snapshot = inspected.snapshot
    if (
        activated.plugin_version is None
        or activated.manifest_digest is None
        or snapshot.plugin_version != activated.plugin_version
        or snapshot.manifest_digest != activated.manifest_digest
    ):
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority settings do not match the activated plugin release."
        )
    try:
        selected = selected_domain_record_authority_mode_id(
            declaration,
            snapshot.settings,
        )
    except DomainRecordAuthorityValidationError as exc:
        raise DomainRecordAuthorityUnavailable(
            "Domain-record authority selection is unavailable."
        ) from exc
    return ResolvedDomainRecordAuthority(
        mode=_mode(declaration.modes, selected),
        settings_revision=snapshot.revision,
    )


def _mode(
    modes: tuple[DomainRecordAuthorityModeDeclaration, ...],
    mode_id: str,
) -> DomainRecordAuthorityModeDeclaration:
    matches = tuple(mode for mode in modes if mode.id == mode_id)
    if len(matches) != 1:
        raise DomainRecordAuthorityUnavailable("Domain-record authority selection is unavailable.")
    return matches[0]


__all__ = (
    "DomainRecordAuthorityUnavailable",
    "ResolvedDomainRecordAuthority",
    "resolve_domain_record_authority",
)
