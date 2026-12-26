"""Browser-binding registration identity and projection values shared by native stores."""

from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
)

COLUMNS = """
    binding_id, binding_brane_id, installation_id, actor_id, shell_origin,
    credential_schema, public_spki_base64url, registration_request_id,
    registration_grant_id, registered_event_id, registered_at,
    lifecycle_state, latest_lifecycle_event_id, revocation_request_id,
    revoked_event_id, revocation_reason_code, revoked_at, last_used_at
"""


def same_registration(
    binding: LocalShellBrowserBinding,
    value: LocalShellBrowserBindingRegistration,
) -> bool:
    return (
        binding.binding_id == value.binding_id
        and binding.binding_brane_id == value.binding_brane_id
        and binding.installation_id == value.installation_id
        and binding.actor_id == value.actor_id
        and binding.shell_origin == value.shell_origin
        and binding.credential_schema == value.credential_schema
        and binding.public_spki_base64url == value.public_spki_base64url
        and binding.registration_request_id == value.registration_request_id
        and binding.registration_grant_id == value.registration_grant_id
    )


def _registration_fields(
    value: LocalShellBrowserBindingRegistration | LocalShellBrowserBinding,
) -> tuple[str, ...]:
    return (
        value.binding_id,
        value.binding_brane_id,
        value.installation_id,
        value.actor_id,
        value.shell_origin,
        value.credential_schema,
        value.public_spki_base64url,
        value.registration_request_id,
        value.registration_grant_id,
    )


def registration_values(
    value: LocalShellBrowserBindingRegistration, event_id: str, registered_at: str
) -> tuple[str, ...]:
    return (*_registration_fields(value), event_id, registered_at, event_id)


def rebuilt_values(binding: LocalShellBrowserBinding) -> tuple[str | None, ...]:
    # The rebuild statement always resets the observational last_used_at to NULL.
    return (
        *_registration_fields(binding),
        binding.registered_event_id,
        binding.registered_at,
        binding.lifecycle_state,
        binding.latest_lifecycle_event_id,
        binding.revocation_request_id,
        binding.revoked_event_id,
        binding.revocation_reason_code,
        binding.revoked_at,
    )
