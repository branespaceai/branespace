"""SQLite row decoding and compatibility exports for neutral browser authority."""

from branespace.kernel.domain.governance.http_command_authority import (
    BINDING_ACTOR_ID,
    BINDING_BRANE_TYPE,
    BINDING_CREDENTIAL_SCHEMA,
    BINDING_EVENT_SOURCE,
    BINDING_REGISTERED_EVENT_TYPE,
    BINDING_REVOCATION_REASONS,
    BINDING_REVOKED_EVENT_TYPE,
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    LocalShellBrowserBindingValidationError,
    registration_payload,
    revocation_payload,
)


def binding_from_row(row: object) -> LocalShellBrowserBinding:
    try:
        return LocalShellBrowserBinding(
            binding_id=row["binding_id"],
            binding_brane_id=row["binding_brane_id"],
            installation_id=row["installation_id"],
            actor_id=row["actor_id"],
            shell_origin=row["shell_origin"],
            credential_schema=row["credential_schema"],
            public_spki_base64url=row["public_spki_base64url"],
            registration_request_id=row["registration_request_id"],
            registration_grant_id=row["registration_grant_id"],
            registered_event_id=row["registered_event_id"],
            registered_at=row["registered_at"],
            lifecycle_state=row["lifecycle_state"],
            latest_lifecycle_event_id=row["latest_lifecycle_event_id"],
            revocation_request_id=row["revocation_request_id"],
            revoked_event_id=row["revoked_event_id"],
            revocation_reason_code=row["revocation_reason_code"],
            revoked_at=row["revoked_at"],
            last_used_at=row["last_used_at"],
        )
    except (KeyError, TypeError) as exc:
        raise LocalShellBrowserBindingValidationError(
            "browser-binding projection row is invalid."
        ) from exc


__all__ = (
    "BINDING_ACTOR_ID",
    "BINDING_BRANE_TYPE",
    "BINDING_CREDENTIAL_SCHEMA",
    "BINDING_EVENT_SOURCE",
    "BINDING_REGISTERED_EVENT_TYPE",
    "BINDING_REVOKED_EVENT_TYPE",
    "BINDING_REVOCATION_REASONS",
    "LocalShellBrowserBinding",
    "LocalShellBrowserBindingRegistration",
    "LocalShellBrowserBindingRevocation",
    "LocalShellBrowserBindingValidationError",
    "binding_from_row",
    "registration_payload",
    "revocation_payload",
)
