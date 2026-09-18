"""Closed host selection journal encoding over the neutral immutable-slot reducer."""

from __future__ import annotations

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationIdentity,
    ExternalRegistrationSlot,
)

from .._protocol.selections import OAuthClientRegistrationSelection
from .._protocol.values import OAuthContractValidationError, bounded_value, digest, identity, record
from .registration_events import REGISTRATION_EVENT_SOURCE

SELECTION_EVENT_SOURCE = REGISTRATION_EVENT_SOURCE
SELECTION_PUBLISHED_EVENT = (
    "kernel.connection_authorization.oauth.client_registration_selection.published"
)
SELECTION_CLEARED_EVENT = (
    "kernel.connection_authorization.oauth.client_registration_selection.cleared"
)
SELECTION_EVENTS = (SELECTION_PUBLISHED_EVENT, SELECTION_CLEARED_EVENT)
_BASE = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "selection_id",
        "slot_digest",
        "record_digest",
        "expected_slot_revision",
    )
)
_PUBLISHED = _BASE | {"selection_record", "supersedes_selection_id_and_digest"}


def _invalid():
    raise OAuthContractValidationError("oauth_selection_event_invalid")


def _coordinate(current):
    return (
        None
        if current is None
        else {"selection_id": current.registration_id, "record_digest": current.record_digest}
    )


def _identity(value):
    if value is None:
        return None
    value = record(value, ("selection_id", "record_digest"))
    return ExternalRegistrationIdentity(value["selection_id"], value["record_digest"])


def selection_event(expected, replacement=None):
    if type(expected) is not ExternalRegistrationSlot or (
        replacement is not None and type(replacement) is not OAuthClientRegistrationSelection
    ):
        _invalid()
    publishing = replacement is not None
    current = (
        ExternalRegistrationIdentity(replacement.payload["selection_id"], replacement.digest)
        if publishing
        else expected.current
    )
    if current is None:
        _invalid()
    payload = {
        "schema_version": 1,
        "subject_id": current.registration_id,
        "revision": 1 if publishing else 2,
        "expected_revision": 0 if publishing else 1,
        "selection_id": current.registration_id,
        "slot_digest": expected.slot_digest,
        "record_digest": current.record_digest,
        "expected_slot_revision": expected.revision,
    }
    if publishing:
        payload |= {
            "selection_record": replacement.payload,
            "supersedes_selection_id_and_digest": _coordinate(expected.current),
        }
    kind = SELECTION_PUBLISHED_EVENT if publishing else SELECTION_CLEARED_EVENT
    replay_selection_event(expected, kind, payload)
    return kind, bounded_value(payload, maximum_bytes=65536)


def replay_selection_event(current, event_type, payload):
    if type(current) is not ExternalRegistrationSlot or event_type not in SELECTION_EVENTS:
        _invalid()
    publishing = event_type == SELECTION_PUBLISHED_EVENT
    value = record(bounded_value(payload, maximum_bytes=65536), _PUBLISHED if publishing else _BASE)
    identity(value["subject_id"])
    identity(value["selection_id"])
    digest(value["record_digest"])
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or value["revision"] != (1 if publishing else 2)
        or type(value["expected_revision"]) is not int
        or value["expected_revision"] != (0 if publishing else 1)
        or type(value["expected_slot_revision"]) is not int
        or value["expected_slot_revision"] != current.revision
        or value["subject_id"] != value["selection_id"]
        or value["slot_digest"] != current.slot_digest
    ):
        _invalid()
    incoming = ExternalRegistrationIdentity(value["selection_id"], value["record_digest"])
    if not publishing:
        return current.retire(expected=current, retiring=incoming), None
    selected = OAuthClientRegistrationSelection(value["selection_record"])
    if (
        selected.payload["selection_id"] != incoming.registration_id
        or selected.digest != incoming.record_digest
        or selected.payload["slot_digest"] != current.slot_digest
        or selected.payload["revision"] != current.revision + 1
    ):
        _invalid()
    predecessor = _identity(value["supersedes_selection_id_and_digest"])
    return current.publish(
        expected=ExternalRegistrationSlot(
            current.slot_digest, value["expected_slot_revision"], predecessor
        ),
        replacement=incoming,
        supersedes=predecessor,
    ), selected
