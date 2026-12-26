"""Browser-binding registration identity and projection values shared by native stores."""

from dataclasses import replace
from uuid import RFC_4122, UUID

from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    replay_browser_binding_events,
)
from branespace.kernel.ports.governance.browser_bindings import (
    BindingProjectionError,
    BindingStoreError,
)

COLUMNS = """
    binding_id, binding_brane_id, installation_id, actor_id, shell_origin,
    credential_schema, public_spki_base64url, registration_request_id,
    registration_grant_id, registered_event_id, registered_at,
    lifecycle_state, latest_lifecycle_event_id, revocation_request_id,
    revoked_event_id, revocation_reason_code, revoked_at, last_used_at
"""

REGISTRATION_IDENTITIES = (
    "binding_id",
    "binding_brane_id",
    "registration_request_id",
    "registration_grant_id",
)
_REGISTRATION_COLUMNS = frozenset(REGISTRATION_IDENTITIES)


def require_store_identity(expected_store_id: str) -> None:
    try:
        identity = UUID(expected_store_id) if type(expected_store_id) is str else None
    except ValueError:
        identity = None
    if identity is None or str(identity) != expected_store_id or identity.variant != RFC_4122:
        raise ValueError("An exact Core store identity is required.")


def require_registration_column(column: str) -> None:
    if column not in _REGISTRATION_COLUMNS:
        raise ValueError("binding lookup column is unsupported.")


def require_registration(
    registration: LocalShellBrowserBindingRegistration, active_binding_limit: int
) -> None:
    if type(registration) is not LocalShellBrowserBindingRegistration:
        raise TypeError("registration must be exact.")
    if type(active_binding_limit) is not int or not 1 <= active_binding_limit <= 1024:
        raise ValueError("active binding limit is invalid.")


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


def active_binding_ids(canonical, projected, maximum: int):
    if len(canonical) > maximum or len(projected) > maximum:
        raise BindingStoreError("active browser-binding projection exceeds its closed limit.")
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or set(canonical_ids) != set(projected_ids):
        raise BindingProjectionError(
            "active browser-binding projection contradicts canonical history."
        )
    return canonical_ids


def inventory_binding_ids(canonical, projected):
    canonical_ids = tuple(row["binding_id"] for row in canonical)
    projected_ids = tuple(row["binding_id"] for row in projected)
    if len(set(canonical_ids)) != len(canonical_ids) or canonical_ids != projected_ids:
        raise BindingProjectionError("browser-binding inventory contradicts canonical history.")
    return canonical_ids


def registered_binding_id(facts) -> str:
    if len(facts) != 1:
        raise BindingProjectionError("browser-binding registration provenance is ambiguous.")
    binding_id = facts[0].payload.get("binding_id")
    if type(binding_id) is not str:
        raise BindingProjectionError("browser-binding registration identity is invalid.")
    return binding_id


def checked_binding_history(events, brane):
    try:
        return replay_browser_binding_events(events, {} if brane is None else {brane.id: brane})
    except ValueError, TypeError, KeyError:
        raise BindingProjectionError("browser-binding canonical history is invalid.") from None


def checked_binding_projection(
    binding_id, projected, binding, canonical
) -> LocalShellBrowserBinding:
    if (
        binding is None
        or projected != binding
        or replace(binding, last_used_at=None) != canonical.get(binding_id)
    ):
        raise BindingProjectionError("browser-binding projection contradicts canonical history.")
    return binding
