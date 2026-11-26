"""Deterministic reduction of source-scoped trust, observations and receipts."""

import base64
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    validate_plugin_registry_command_origin,
    validate_plugin_registry_source_id,
    validate_plugin_registry_source_revision,
    validate_sha256_digest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

EVENT_TYPE = "kernel.plugin_registry.acquisition.v1"
EVENT_SOURCE = "kernel.plugin_registry.acquisition"
ROLES = frozenset(("root", "timestamp", "snapshot", "targets"))


class AcquisitionAuthorityError(ValueError):
    """Invalid or stale acquisition facts; never a provider-specific exception."""


def closed(value, names):
    if not isinstance(value, Mapping) or set(value) != set(names.split()):
        raise AcquisitionAuthorityError("Acquisition fact shape is invalid.")


def sha(value):
    if not isinstance(value, str):
        raise AcquisitionAuthorityError("Acquisition digest is invalid.")
    validate_sha256_digest("acquisition digest", "sha256:" + value)
    return value


def fact_digest(value):
    raw = json.dumps(
        to_json_compatible(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    return hashlib.sha256(raw).hexdigest()


def require_observations(previous, current):
    if not isinstance(current, Mapping) or not set(current) <= ROLES or "root" not in current:
        raise AcquisitionAuthorityError("Acquisition metadata observations are invalid.")
    for item in current.values():
        closed(item, "version sha256")
        sha(item["sha256"])
        if type(item["version"]) is not int or not 1 <= item["version"] < 2**63:
            raise AcquisitionAuthorityError("Acquisition metadata version is invalid.")
    for role, old in previous.items():
        new = current.get(role)
        if (
            new is None
            or new["version"] < old["version"]
            or (new["version"] == old["version"] and new != old)
        ):
            raise AcquisitionAuthorityError(
                "Acquisition metadata rolled back or changed at the same version."
            )


def require_source(record, revision=None):
    if (
        record is None
        or record.status is not PluginRegistrySourceStatus.ACTIVE
        or not record.document.enabled
    ):
        raise AcquisitionAuthorityError("Registry source is absent, deleted or disabled.")
    if revision is not None and record.revision != validate_plugin_registry_source_revision(
        revision
    ):
        raise AcquisitionAuthorityError(
            "Registry source revision changed; inspect its current state."
        )
    return record


@dataclass
class AcquisitionState:
    source_id: str
    identity: str
    binding_id: str | None = None
    history_id: str | None = None
    bootstrap: bytes | None = None
    high_water: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)
    head: str | None = None

    def require_history(self, history_id):
        if self.binding_id is None:
            raise AcquisitionAuthorityError(
                "This registry source has no confirmed acquisition root."
            )
        if self.history_id != history_id:
            raise AcquisitionAuthorityError(
                "Acquisition trust belongs to an earlier Core history; explicit recovery is required."
            )

    def apply(self, payload):
        closed(
            payload,
            "schema_version source_id identity binding_id history_id previous_fact "
            "previous_revision revision kind body command_origin",
        )
        if (
            type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["source_id"] != self.source_id
            or payload["identity"] != self.identity
            or payload["previous_fact"] != self.head
        ):
            raise AcquisitionAuthorityError("Acquisition fact chain is inconsistent.")
        validate_plugin_registry_command_origin(payload["command_origin"])
        validate_plugin_registry_source_revision(payload["previous_revision"])
        validate_plugin_registry_source_revision(payload["revision"])
        if payload["previous_revision"] == payload["revision"]:
            raise AcquisitionAuthorityError("Acquisition fact did not advance source revision.")
        if not isinstance(payload["binding_id"], str) or not re.fullmatch(
            r"registry_trust_[0-9a-f]{32}", payload["binding_id"]
        ):
            raise AcquisitionAuthorityError("Acquisition binding identity is invalid.")
        try:
            if str(UUID(payload["history_id"])) != payload["history_id"]:
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise AcquisitionAuthorityError("Acquisition history identity is invalid.") from None
        body = payload["body"]
        if payload["kind"] == "trust":
            closed(body, "root_sha256 root_base64")
            if self.binding_id is not None:
                raise AcquisitionAuthorityError(
                    "Acquisition bootstrap trust cannot be replaced in place."
                )
            try:
                raw = base64.b64decode(body["root_base64"], validate=True)
            except ValueError, TypeError:
                raise AcquisitionAuthorityError(
                    "Acquisition bootstrap bytes are invalid."
                ) from None
            if not 1 <= len(raw) <= 65536 or hashlib.sha256(raw).hexdigest() != sha(
                body["root_sha256"]
            ):
                raise AcquisitionAuthorityError("Acquisition bootstrap digest is invalid.")
            self.binding_id, self.history_id, self.bootstrap = (
                payload["binding_id"],
                payload["history_id"],
                raw,
            )
            self.high_water = {"root": {"version": 1, "sha256": body["root_sha256"]}}
        else:
            self.require_history(payload["history_id"])
            if payload["binding_id"] != self.binding_id:
                raise AcquisitionAuthorityError("Acquisition binding changed.")
            if payload["kind"] == "observation":
                closed(body, "metadata")
                require_observations(self.high_water, body["metadata"])
                self.high_water = to_json_compatible(body["metadata"])
            elif payload["kind"] == "receipt":
                closed(
                    body,
                    "plugin_id version name package_sha256 manifest_sha256 release_sha256 "
                    "source_root manifest_path metadata",
                )
                for name in ("plugin_id", "version", "name", "source_root", "manifest_path"):
                    if not isinstance(body[name], str) or not 1 <= len(body[name]) <= 4096:
                        raise AcquisitionAuthorityError("Acquisition receipt identity is invalid.")
                for name in ("package_sha256", "manifest_sha256", "release_sha256"):
                    sha(body[name])
                if set(body["metadata"]) != ROLES or body["metadata"] != self.high_water:
                    raise AcquisitionAuthorityError(
                        "Acquisition receipt lacks the current verified metadata."
                    )
                coordinate = (body["plugin_id"], body["version"])
                previous = self.receipts.get(coordinate)
                if previous and any(
                    previous[name] != body[name]
                    for name in (
                        "package_sha256",
                        "manifest_sha256",
                        "release_sha256",
                        "source_root",
                        "manifest_path",
                    )
                ):
                    raise AcquisitionAuthorityError(
                        "A previously acquired release changed its immutable bytes."
                    )
                self.receipts[coordinate] = to_json_compatible(body)
            else:
                raise AcquisitionAuthorityError("Unknown acquisition fact kind.")
        self.head = fact_digest(payload)


def read_state(session, record: PluginRegistrySourceRecord):
    validate_plugin_registry_source_id(record.source_id)
    state = AcquisitionState(record.source_id, record.document.identity_digest)
    from branespace.kernel.ports.substrate.events import EventReadWindow

    events, cursor = [], 0
    while True:
        window = EventReadWindow(
            (EVENT_TYPE, PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE),
            256,
            source_id=record.source_id,
            after_sequence=cursor,
        )
        (page,) = session.events.read_event_windows((window,))
        events.extend(page)
        if len(page) < window.limit:
            break
        if page[-1].sequence <= cursor:
            raise AcquisitionAuthorityError("Acquisition fact cursor did not advance.")
        cursor = page[-1].sequence
    revisions = {
        event.payload["revision"]: event.payload
        for event in events
        if event.event_type == PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE
        and event.payload.get("source_id") == record.source_id
    }
    for event in events:
        if event.event_type != EVENT_TYPE or event.payload.get("source_id") != record.source_id:
            continue
        replacement = revisions.get(event.payload.get("revision"))
        if (
            event.source != EVENT_SOURCE
            or replacement is None
            or replacement["previous_revision"] != event.payload.get("previous_revision")
            or replacement["identity_digest"] != state.identity
            or replacement.get("acquisition_fact_digest") != "sha256:" + fact_digest(event.payload)
        ):
            raise AcquisitionAuthorityError(
                "Acquisition fact is not coupled to its canonical source revision."
            )
        state.apply(event.payload)
    coupled = {
        "sha256:" + fact_digest(event.payload)
        for event in events
        if event.event_type == EVENT_TYPE and event.payload.get("source_id") == record.source_id
    }
    if any(
        payload.get("acquisition_fact_digest") not in coupled
        for payload in revisions.values()
        if "acquisition_fact_digest" in payload
    ):
        raise AcquisitionAuthorityError(
            "A source revision has lost its canonical acquisition fact."
        )
    return state
