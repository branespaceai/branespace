from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, NoReturn, final

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityValidationError,
    selected_domain_record_authority_mode_id,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_plugin_version,
    validate_plugin_settings_revision,
)


class DomainRecordAuthoritySettingsTransitionValidationError(ValueError):
    """Raised when an authority-changing settings replacement lacks exact admission."""


@final
class DomainRecordAuthoritySettingsTransitionAdmission:
    """Opaque in-process admission bound to one exact settings transition."""

    __slots__ = (
        "__authority_declaration_digest",
        "__expected_revision",
        "__from_mode_id",
        "__manifest_digest",
        "__plugin_id",
        "__plugin_version",
        "__proposed_settings_digest",
        "__seal_key",
        "__to_mode_id",
    )

    def __init__(self) -> None:
        raise TypeError("authority settings transition admissions must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("authority settings transition admissions cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("authority settings transition admissions are immutable.")

    def __repr__(self) -> str:
        return "<Domain-record authority settings transition admission redacted>"


_SEAL_KEY = object()


def seal_domain_record_authority_settings_transition_admission(
    *,
    plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    authority_declaration_digest: str,
    expected_revision: str | None,
    from_mode_id: str,
    to_mode_id: str,
    proposed_settings: Mapping[str, Any],
) -> DomainRecordAuthoritySettingsTransitionAdmission:
    """Seal a transition only after the host ceremony has proved its prerequisites."""

    try:
        plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        plugin_version = validate_plugin_settings_plugin_version(plugin_version)
        expected_revision = validate_plugin_settings_revision(expected_revision)
    except PluginSettingsValidationError as exc:
        raise DomainRecordAuthoritySettingsTransitionValidationError(str(exc)) from exc
    manifest_digest = _sha256("manifest_digest", manifest_digest)
    authority_declaration_digest = _sha256(
        "authority_declaration_digest", authority_declaration_digest
    )
    from_mode_id = _mode_id("from_mode_id", from_mode_id)
    to_mode_id = _mode_id("to_mode_id", to_mode_id)
    if from_mode_id == to_mode_id:
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "authority settings transition admission requires distinct modes."
        )
    proposed_settings_digest = _settings_digest(proposed_settings)
    admission = object.__new__(DomainRecordAuthoritySettingsTransitionAdmission)
    values = {
        "plugin_id": plugin_id,
        "plugin_version": plugin_version,
        "manifest_digest": manifest_digest,
        "authority_declaration_digest": authority_declaration_digest,
        "expected_revision": expected_revision,
        "from_mode_id": from_mode_id,
        "to_mode_id": to_mode_id,
        "proposed_settings_digest": proposed_settings_digest,
        "seal_key": _SEAL_KEY,
    }
    for name, value in values.items():
        object.__setattr__(
            admission,
            f"_DomainRecordAuthoritySettingsTransitionAdmission__{name}",
            value,
        )
    return admission


def require_domain_record_authority_settings_transition_admitted(
    *,
    plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    authority_declaration_digest: str,
    declaration: DomainRecordAuthorityDeclaration,
    current_settings: Mapping[str, Any] | None,
    proposed_settings: Mapping[str, Any],
    expected_revision: str | None,
    admission: DomainRecordAuthoritySettingsTransitionAdmission | None,
) -> None:
    try:
        from_mode_id = selected_domain_record_authority_mode_id(
            declaration,
            current_settings,
        )
        to_mode_id = selected_domain_record_authority_mode_id(
            declaration,
            proposed_settings,
        )
    except DomainRecordAuthorityValidationError as exc:
        raise DomainRecordAuthoritySettingsTransitionValidationError(str(exc)) from exc
    if from_mode_id == to_mode_id:
        return
    if type(admission) is not DomainRecordAuthoritySettingsTransitionAdmission:
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "Changing domain-record authority requires the host-owned dataset-switch ceremony."
        )
    expected = {
        "plugin_id": plugin_id,
        "plugin_version": plugin_version,
        "manifest_digest": manifest_digest,
        "authority_declaration_digest": authority_declaration_digest,
        "expected_revision": expected_revision,
        "from_mode_id": from_mode_id,
        "to_mode_id": to_mode_id,
        "proposed_settings_digest": _settings_digest(proposed_settings),
        "seal_key": _SEAL_KEY,
    }
    try:
        observed = {
            name: object.__getattribute__(
                admission,
                f"_DomainRecordAuthoritySettingsTransitionAdmission__{name}",
            )
            for name in expected
        }
    except (AttributeError, TypeError) as exc:
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "Domain-record authority transition admission is invalid."
        ) from exc
    if observed != expected:
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "Domain-record authority transition admission does not match this replacement."
        )


def _settings_digest(settings: Mapping[str, Any]) -> str:
    if not isinstance(settings, Mapping):
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "proposed_settings must be an object."
        )
    try:
        encoded = canonical_json_bytes(settings)
    except Exception as exc:
        raise DomainRecordAuthoritySettingsTransitionValidationError(
            "proposed_settings cannot be canonically encoded."
        ) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _sha256(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise DomainRecordAuthoritySettingsTransitionValidationError(f"{field_name} is invalid.")
    return value


def _mode_id(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip() or len(value) > 255:
        raise DomainRecordAuthoritySettingsTransitionValidationError(f"{field_name} is invalid.")
    return value


__all__ = (
    "DomainRecordAuthoritySettingsTransitionAdmission",
    "DomainRecordAuthoritySettingsTransitionValidationError",
    "require_domain_record_authority_settings_transition_admitted",
    "seal_domain_record_authority_settings_transition_admission",
)
