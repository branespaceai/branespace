"""Host registration journal encoding; deliberately absent from the public exports.

Stores validate canonical event provenance, retain every introduced identity,
and reject duplicate publication identities. This reducer owns only the closed
encoding and delegates slot transitions to the protocol-neutral kernel rule.
"""

from __future__ import annotations

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationIdentity,
    ExternalRegistrationSlot,
)

from .._protocol.registration import OAuthClientRegistration
from .._protocol.values import OAuthContractValidationError, bounded_value, digest, identity, record

REGISTRATION_EVENT_SOURCE = "kernel.connection_authorizations.oauth"
REGISTRATION_PUBLISHED_EVENT = "kernel.connection_authorization.oauth.client_registration.published"
REGISTRATION_RETIRED_EVENT = "kernel.connection_authorization.oauth.client_registration.retired"
REGISTRATION_EVENTS = (REGISTRATION_PUBLISHED_EVENT, REGISTRATION_RETIRED_EVENT)
_BASE_FIELDS = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "registration_id",
        "slot_digest",
        "record_digest",
    )
)
_PUBLICATION_FIELDS = _BASE_FIELDS | {
    "registration_record",
    "expected_catalog_current",
    "supersedes_registration_id_and_digest",
}


def _invalid():
    raise OAuthContractValidationError("oauth_registration_event_invalid")


def identity_payload(value):
    if value is None:
        return None
    if type(value) is not ExternalRegistrationIdentity:
        _invalid()
    return {"registration_id": value.registration_id, "record_digest": value.record_digest}


def _identity(value):
    if value is None:
        return None
    value = record(value, ("registration_id", "record_digest"))
    return ExternalRegistrationIdentity(**value)


def publication_event(expected, replacement):
    if (
        type(expected) is not ExternalRegistrationSlot
        or type(replacement) is not OAuthClientRegistration
    ):
        _invalid()
    value = replacement.payload
    if value["slot_digest"] != expected.slot_digest:
        _invalid()
    result = {
        "schema_version": 1,
        "subject_id": value["registration_id"],
        "revision": 1,
        "expected_revision": 0,
        "registration_id": value["registration_id"],
        "slot_digest": expected.slot_digest,
        "record_digest": replacement.digest,
        "registration_record": value,
        "expected_catalog_current": {
            "revision": expected.revision,
            "current": identity_payload(expected.current),
        },
        "supersedes_registration_id_and_digest": identity_payload(expected.current),
    }
    replay_registration_event(expected, REGISTRATION_PUBLISHED_EVENT, result)
    return bounded_value(result, maximum_bytes=65_536)


def retirement_event(expected):
    if type(expected) is not ExternalRegistrationSlot or expected.current is None:
        _invalid()
    result = {
        "schema_version": 1,
        "subject_id": expected.current.registration_id,
        "revision": 2,
        "expected_revision": 1,
        "registration_id": expected.current.registration_id,
        "slot_digest": expected.slot_digest,
        "record_digest": expected.current.record_digest,
    }
    replay_registration_event(expected, REGISTRATION_RETIRED_EVENT, result)
    return bounded_value(result, maximum_bytes=65_536)


def replay_registration_event(current, event_type, payload):
    if type(current) is not ExternalRegistrationSlot or event_type not in REGISTRATION_EVENTS:
        _invalid()
    publishing = event_type == REGISTRATION_PUBLISHED_EVENT
    value = record(
        bounded_value(payload, maximum_bytes=65_536),
        _PUBLICATION_FIELDS if publishing else _BASE_FIELDS,
    )
    identity(value["subject_id"])
    identity(value["registration_id"])
    digest(value["record_digest"])
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or value["revision"] != (1 if publishing else 2)
        or type(value["expected_revision"]) is not int
        or value["expected_revision"] != (0 if publishing else 1)
        or value["subject_id"] != value["registration_id"]
        or value["slot_digest"] != current.slot_digest
    ):
        _invalid()
    incoming = ExternalRegistrationIdentity(value["registration_id"], value["record_digest"])
    if not publishing:
        return current.retire(expected=current, retiring=incoming), None
    registration = OAuthClientRegistration(value["registration_record"])
    if (
        registration.payload["registration_id"] != incoming.registration_id
        or registration.digest != incoming.record_digest
        or registration.payload["slot_digest"] != current.slot_digest
    ):
        _invalid()
    expected = record(value["expected_catalog_current"], ("revision", "current"))
    return current.publish(
        expected=ExternalRegistrationSlot(
            current.slot_digest, expected["revision"], _identity(expected["current"])
        ),
        replacement=incoming,
        supersedes=_identity(value["supersedes_registration_id_and_digest"]),
    ), registration


def registration_publication(payload):
    """Decode one immutable publication's resulting slot, without replaying history.

    The store owns canonical provenance, uniqueness and the current pointer. This
    parser validates the complete event encoding using the ordinary reducer.
    """
    value = record(bounded_value(payload, maximum_bytes=65_536), _PUBLICATION_FIELDS)
    expected = record(value["expected_catalog_current"], ("revision", "current"))
    predecessor = ExternalRegistrationSlot(
        value["slot_digest"], expected["revision"], _identity(expected["current"])
    )
    return replay_registration_event(predecessor, REGISTRATION_PUBLISHED_EVENT, value)


def registration_head(event_type, payload, previous=None):
    """Interpret the indexed slot head; retirement also needs its exact predecessor."""
    if event_type == REGISTRATION_PUBLISHED_EVENT:
        return registration_publication(payload)
    if event_type != REGISTRATION_RETIRED_EVENT or previous is None:
        _invalid()
    previous_type, previous_payload = previous
    if previous_type != REGISTRATION_PUBLISHED_EVENT:
        _invalid()
    predecessor, _ = registration_publication(previous_payload)
    return replay_registration_event(predecessor, event_type, payload)
