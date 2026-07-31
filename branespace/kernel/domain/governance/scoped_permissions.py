from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
    RiskClass,
    require_non_empty,
    validate_risk_class,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SCOPED_PERMISSION_EVENT_SOURCE = "kernel.permissions"
SCOPED_PERMISSION_GRANTED_EVENT_TYPE = "kernel.permission.scoped_granted"
SCOPED_PERMISSION_REVOKED_EVENT_TYPE = "kernel.permission.scoped_revoked"
SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ScopedPermissionGrantStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class ScopedPermissionValidationError(ValueError):
    """Raised when scoped permission contract data is invalid."""


@dataclass(frozen=True)
class ScopedPermissionGrant:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "caller_plugin_id",
            _require_non_empty("caller_plugin_id", self.caller_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            _require_non_empty("capability_name", self.capability_name),
        )
        object.__setattr__(self, "risk_class", _validate_risk_class(self.risk_class))
        object.__setattr__(
            self,
            "authority_scope_schema_id",
            _require_non_empty(
                "authority_scope_schema_id",
                self.authority_scope_schema_id,
            ),
        )
        object.__setattr__(
            self,
            "authority_scope_digest",
            validate_scope_digest(self.authority_scope_digest),
        )


@dataclass(frozen=True)
class ScopedPermissionGrantRecord:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope: Mapping[str, Any]
    authority_scope_digest: str
    granted_by: str | None
    granted_at: str
    status: ScopedPermissionGrantStatus = ScopedPermissionGrantStatus.ACTIVE
    revoked_by: str | None = None
    revoked_at: str | None = None

    def __post_init__(self) -> None:
        grant = ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.authority_scope_schema_id,
            authority_scope_digest=self.authority_scope_digest,
        )
        object.__setattr__(self, "caller_plugin_id", grant.caller_plugin_id)
        object.__setattr__(self, "capability_name", grant.capability_name)
        object.__setattr__(self, "risk_class", grant.risk_class)
        object.__setattr__(self, "authority_scope_schema_id", grant.authority_scope_schema_id)
        object.__setattr__(self, "authority_scope_digest", grant.authority_scope_digest)
        object.__setattr__(self, "authority_scope", _freeze_authority_scope(self.authority_scope))
        if self.authority_scope_digest != scoped_authority_scope_digest(self.authority_scope):
            raise ScopedPermissionValidationError(
                "authority_scope_digest does not match authority_scope."
            )
        object.__setattr__(self, "status", validate_scoped_grant_status(self.status))

        if self.granted_by is not None:
            object.__setattr__(
                self,
                "granted_by",
                _require_non_empty("granted_by", self.granted_by),
            )
        object.__setattr__(self, "granted_at", _require_non_empty("granted_at", self.granted_at))
        if self.revoked_by is not None:
            object.__setattr__(
                self,
                "revoked_by",
                _require_non_empty("revoked_by", self.revoked_by),
            )
        if self.revoked_at is not None:
            object.__setattr__(
                self,
                "revoked_at",
                _require_non_empty("revoked_at", self.revoked_at),
            )
        if self.status is ScopedPermissionGrantStatus.ACTIVE and (
            self.revoked_by is not None or self.revoked_at is not None
        ):
            raise ScopedPermissionValidationError(
                "active scoped permission grants must not have revoke metadata."
            )
        if self.status is ScopedPermissionGrantStatus.REVOKED and self.revoked_at is None:
            raise ScopedPermissionValidationError(
                "revoked scoped permission grants require revoked_at."
            )

    def to_grant(self) -> ScopedPermissionGrant:
        if self.status is not ScopedPermissionGrantStatus.ACTIVE:
            raise ScopedPermissionValidationError(
                "revoked scoped permission grants are not effective."
            )
        return ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.authority_scope_schema_id,
            authority_scope_digest=self.authority_scope_digest,
        )


def validate_scope_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise ScopedPermissionValidationError("authority_scope_digest must be a string.")
    if SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ScopedPermissionValidationError(
            "authority_scope_digest must use sha256: plus 64 lowercase hex chars."
        )
    return value


def scoped_authority_scope_digest(authority_scope: Mapping[str, Any]) -> str:
    frozen_scope = _freeze_authority_scope(authority_scope)
    payload_json = json.dumps(
        to_json_compatible(frozen_scope),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"sha256:{hashlib.sha256(payload_json.encode('utf-8')).hexdigest()}"


def validate_scoped_grant_status(
    value: ScopedPermissionGrantStatus | str,
) -> ScopedPermissionGrantStatus:
    if isinstance(value, ScopedPermissionGrantStatus):
        return value
    if isinstance(value, str):
        try:
            return ScopedPermissionGrantStatus(value)
        except ValueError as exc:
            raise ScopedPermissionValidationError(
                "scoped permission grant status is not supported."
            ) from exc
    raise ScopedPermissionValidationError("scoped permission grant status must be a string.")


def _freeze_authority_scope(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ScopedPermissionValidationError("authority_scope must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ScopedPermissionValidationError("authority_scope must be JSON-compatible.") from exc
    if not isinstance(compatible_value, dict):
        raise ScopedPermissionValidationError("authority_scope must be a JSON object.")
    return freeze_json_like(compatible_value)


def _require_non_empty(field_name: str, value: str) -> str:
    try:
        require_non_empty(field_name, value)
    except PermissionValidationError as exc:
        raise ScopedPermissionValidationError(str(exc)) from exc
    return value


def _validate_risk_class(value: RiskClass | str) -> RiskClass:
    try:
        return validate_risk_class(value)
    except PermissionValidationError as exc:
        raise ScopedPermissionValidationError(str(exc)) from exc
