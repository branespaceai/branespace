"""Canonical OAuth client setup checks for replay and publication."""


def read_setup_revision(event, previous, *, source, parse):
    if (
        event.source != source
        or event.actor_id != "local.node.operator"
        or set(event.payload) != {"record", "record_digest"}
    ):
        raise ValueError("client_setup_journal_invalid")
    value = parse(event.payload["record"])
    if value.digest != event.payload["record_digest"]:
        raise ValueError("client_setup_journal_invalid")
    if previous:
        previous.require_successor(value)
    elif value.payload["revision"] != 1 or value.payload["state"] != "metadata_review":
        raise ValueError("client_setup_journal_invalid")
    return value


def require_setup_successor(expected, value):
    if expected and value.payload["id"] == expected.payload["id"]:
        expected.require_successor(value)
    elif (
        value.payload["revision"] != 1
        or value.payload["state"] != "metadata_review"
        or expected
        and expected.payload["state"] not in ("ready", "declined", "failed_no_effect")
    ):
        raise ValueError("client_setup_conflict")
