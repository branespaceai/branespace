from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
    get_plugin_settings,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    DomainRecordAuthorityValidationError,
    domain_record_declaration_set_digest,
    selected_domain_record_authority_mode_id,
)

from .catalog import ActivatedDomainRecordType, list_activated_domain_record_types


class DomainRecordAuthorityUnavailable(RuntimeError):
    """Raised when the selected authority cannot be proven current."""


class DomainRecordAuthorityConflict(ValueError):
    """The caller's observed dataset no longer matches the host-selected authority."""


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


def local_domain_record_authority_coordinate_digest(
    records: tuple[ActivatedDomainRecordType, ...],
    *,
    selected: ResolvedDomainRecordAuthority,
) -> str:
    # Preserve the v1 shape (and pre-settings coordinates), but not a mutable
    # configuration revision in the identity of the canonical local dataset.
    return _local_coordinate_digest(records, selected=selected, settings_revision=None)


def _local_coordinate_digest(
    records: tuple[ActivatedDomainRecordType, ...],
    *,
    selected: ResolvedDomainRecordAuthority,
    settings_revision: str | None,
) -> str:
    anchor = records[0]
    payload = {
        "protocol": "branespace.domain_record_authority_coordinate.v1",
        "kind": "core_local",
        "declaring_plugin_id": anchor.declaring_plugin_id,
        "plugin_version": anchor.plugin_version,
        "manifest_digest": anchor.manifest_digest,
        "runtime_artifact_revision": anchor.runtime_artifact_revision,
        "mode_id": selected.mode.id,
        "settings_revision": settings_revision,
        "authority_declaration_digest": anchor.authority_digest,
        "record_declaration_set_digest": domain_record_declaration_set_digest(
            anchor.declaring_plugin_id,
            tuple(item.declaration for item in records),
        ),
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def require_expected_domain_record_authority(
    authority: ResolvedDomainRecordAuthority,
    expected: Mapping[str, Any] | None,
    *,
    scope_digest: str | None = None,
) -> None:
    """Compare host-owned coordinates; this never selects a dataset or grants access."""
    if expected is None:
        return
    if (
        set(expected) != {"mode_id", "settings_revision", "scope_digest"}
        or expected["mode_id"] != authority.mode.id
        or (
            not authority.is_core_local
            and expected["settings_revision"] != authority.settings_revision
        )
        or (scope_digest is not None and expected["scope_digest"] != scope_digest)
    ):
        raise DomainRecordAuthorityConflict("Domain-record authority changed. Reopen the record.")


def require_expected_local_domain_record_authority(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    expected_authority: Mapping[str, Any] | None,
) -> None:
    if expected_authority is None:
        return
    records = tuple(
        item
        for item in list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
        )
        if item.declaring_plugin_id == declaring_plugin_id
    )
    if not records:
        raise DomainRecordAuthorityConflict("Domain-record authority is no longer current.")
    authority = resolve_domain_record_authority(app_home=app_home, activated=records[0])
    if not authority.is_core_local:
        raise DomainRecordAuthorityConflict("Domain-record authority changed. Reopen the record.")
    require_expected_domain_record_authority(
        authority,
        expected_authority,
        scope_digest=local_domain_record_authority_coordinate_digest(records, selected=authority),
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
    "DomainRecordAuthorityConflict",
    "local_domain_record_authority_coordinate_digest",
    "require_expected_domain_record_authority",
    "require_expected_local_domain_record_authority",
    "DomainRecordAuthorityUnavailable",
    "ResolvedDomainRecordAuthority",
    "resolve_domain_record_authority",
)
