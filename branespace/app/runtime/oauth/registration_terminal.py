"""Fixed controlling-terminal registration review; stdin and Boolean flags are not consent."""

from __future__ import annotations

import json

from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    identity_payload,
)


def review_oauth_client_registration(
    *, registration, expected_slot, connection_id, connection_revision, endpoint
):
    value = {
        "registration": to_json_compatible(registration.payload),
        "record_digest": registration.digest,
        "connection_id": connection_id,
        "connection_revision": connection_revision,
        "protected_resource_endpoint": endpoint,
        "expected_catalog_revision": expected_slot.revision,
        "supersedes": identity_payload(expected_slot.current),
    }
    phrase = "REGISTER " + registration.payload["registration_id"]
    display = (
        "Register this OAuth client for the exact local source shown below.\n"
        "This records client identity. Connecting to the server requires separate approvals.\n\n"
        + json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2)
        + "\n\nType "
        + phrase
        + " to register, or any other line to cancel:\n"
    ).encode("ascii")
    with open_local_computer_execution_controlling_terminal() as terminal:
        return terminal.present_and_confirm_prepared(
            display_bytes=display, expected_phrase=phrase.encode("ascii")
        )


def select_oauth_client_registration(*, snapshot):
    """Core supplies immutable options; even one option requires its exact visible phrase."""
    options = snapshot["options"]
    phrases = tuple(("SELECT " + option["option_id"]).encode("ascii") for option in options)
    display = (
        "Choose the OAuth client registration for this exact source.\n"
        "This saves a choice. Connecting requires separate approvals.\n\n"
        + json.dumps(
            to_json_compatible(snapshot),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
        + "\n\nType one SELECT phrase shown below, or CANCEL:\n"
        + "\n".join(phrase.decode("ascii") for phrase in phrases)
        + "\nCANCEL\n"
    ).encode("ascii")
    with open_local_computer_execution_controlling_terminal() as terminal:
        selected = terminal.present_and_select_exact(
            display_bytes=display, accepted_phrases=phrases + (b"CANCEL",)
        )
    return None if selected == len(options) else options[selected]["option_id"]


def select_oauth_metadata_adapter(*, snapshot):
    options = snapshot["options"]
    phrases = tuple(("SELECT " + option["option_id"]).encode("ascii") for option in options)
    display = (
        "Choose the metadata adapter for this OAuth discovery attempt.\n"
        "The selected plugin receives only public metadata after a separate review.\n\n"
        + json.dumps(
            to_json_compatible(snapshot),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
        + "\n\nType one SELECT phrase, or CANCEL:\n"
        + "\n".join(phrase.decode("ascii") for phrase in phrases)
        + "\nCANCEL\n"
    ).encode("ascii")
    if len(display) > 131072:
        raise ValueError("oauth_terminal_rendering_unavailable")
    with open_local_computer_execution_controlling_terminal() as terminal:
        selected = terminal.present_and_select_exact(
            display_bytes=display, accepted_phrases=phrases + (b"CANCEL",)
        )
    return None if selected == len(options) else options[selected]["option_id"]


def oauth_discovery_display(*, rendering):
    phrase = "DISCOVER " + rendering["review"]["approval_id"]
    display = (
        "Review OAuth public metadata discovery for this connection.\n"
        "Approval permits at most one HTTPS GET to each of the two metadata URLs below.\n"
        "The server metadata is untrusted. The host will validate it before continuing.\n"
        "Browser sign-in and credential exchange require the next separate approval.\n\n"
        + json.dumps(
            to_json_compatible(rendering),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
        + "\n\nType "
        + phrase
        + " to approve these reads, or any other line to deny:\n"
    ).encode("ascii")
    if len(display) > 131072:
        raise ValueError("oauth_terminal_rendering_unavailable")
    return display


def review_oauth_metadata_discovery(*, display, approval):
    with open_local_computer_execution_controlling_terminal() as terminal:
        return terminal.present_and_confirm_prepared(
            display_bytes=display,
            expected_phrase=("DISCOVER " + approval.payload["approval_id"]).encode("ascii"),
        )


def oauth_ceremony_display(*, rendering):
    phrase = "CONNECT " + rendering["review"]["approval_id"]
    replacement = (
        "This explicitly replaces the prior authorization with a new generation.\n"
        "Prior uncertain operations remain recorded; existing tool bindings require a fresh review.\n"
        if rendering.get("operation_kind") == "reauthorize"
        else ""
    )
    display = (
        "Review this OAuth connection.\n"
        + replacement
        + "Approval opens the shown sign-in endpoint and permits one authorization-code exchange.\n"
        "The requested scopes and optional background refresh permission are shown below.\n"
        "This resource will receive the access token. Trust it to keep that token confidential.\n"
        "Its responses may reach tool callers, the catalog display, or your selected model.\n"
        "Responses remain untrusted. Token-reflection checks cannot detect every encoding.\n\n"
        + json.dumps(
            to_json_compatible(rendering),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
        + "\n\nType "
        + phrase
        + " to approve, or any other line to deny:\n"
    ).encode("ascii")
    if len(display) > 131072:
        raise ValueError("oauth_terminal_rendering_unavailable")
    return display


def review_oauth_ceremony(*, display, approval):
    with open_local_computer_execution_controlling_terminal() as terminal:
        return terminal.present_and_confirm_prepared(
            display_bytes=display,
            expected_phrase=("CONNECT " + approval.payload["approval_id"]).encode("ascii"),
        )
