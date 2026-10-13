"""Bounded non-secret setup custody; never a replacement Core event ledger."""

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_claims import BootCredentialClaim
from branespace.bootstrap.storage.files import _directory, _publish_bytes, _read_bytes
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

SETUP_FILENAME = "core-storage.setup.json"
MAX_SETUP_INTENTS = 8
MAX_SETUP_BYTES = 524288
_SCHEMA = "branespace.core_storage_setup.v1"
_STATES = frozenset(
    {"planned", "writing", "credentials_verified", "storage_entered", "published", "abandoned"}
)
_CREDENTIAL_STATES = frozenset(
    {"unentered", "write_entered", "verified", "delete_entered", "deleted"}
)
_TRANSITIONS = {
    "planned": {"planned", "writing", "credentials_verified", "abandoned"},
    "writing": {"writing", "credentials_verified", "abandoned"},
    "credentials_verified": {"credentials_verified", "storage_entered", "abandoned"},
    "storage_entered": {"storage_entered", "published"},
    "published": {"published"},
    "abandoned": {"abandoned"},
}
_CREDENTIAL_TRANSITIONS = {
    "unentered": {"unentered", "write_entered"},
    "write_entered": {"write_entered", "verified"},
    "verified": {"verified", "delete_entered"},
    "delete_entered": {"delete_entered", "deleted"},
    "deleted": {"deleted"},
}


def _invalid() -> CoreStorageUnavailable:
    return CoreStorageUnavailable("Core setup custody is unavailable or inconsistent.")


@dataclass(frozen=True, slots=True)
class CredentialCustody:
    claim: BootCredentialClaim
    state: str = "unentered"

    def __post_init__(self):
        if type(self.claim) is not BootCredentialClaim or self.state not in _CREDENTIAL_STATES:
            raise _invalid()

    def to_payload(self):
        return {"claim": self.claim.to_payload(), "state": self.state}

    @classmethod
    def from_payload(cls, value):
        if type(value) is not dict or set(value) != {"claim", "state"}:
            raise _invalid()
        return cls(BootCredentialClaim.from_payload(value["claim"]), value["state"])


@dataclass(frozen=True, slots=True)
class CoreSetupIntent:
    binding: CoreStorageBinding
    destination: bytes | None = None
    credentials: tuple[CredentialCustody, ...] = ()
    state: str = "planned"
    revision: int = 1

    def __post_init__(self):
        if (
            type(self.binding) is not CoreStorageBinding
            or self.binding != self.binding.initial_binding
            or type(self.revision) is not int
            or not 1 <= self.revision < 2**63
            or self.state not in _STATES
            or type(self.credentials) is not tuple
            or len(self.credentials) not in (0, 2)
        ):
            raise _invalid()
        if self.destination is None:
            if self.credentials or self.binding.destination_digest is not None:
                raise _invalid()
        elif (
            type(self.destination) is not bytes
            or not 0 < len(self.destination) <= 32768
            or len(self.credentials) != 2
            or hashlib.sha256(self.destination).hexdigest() != self.binding.destination_digest
        ):
            raise _invalid()
        if self.credentials:
            if any(type(item) is not CredentialCustody for item in self.credentials):
                raise _invalid()
            if {item.claim.role for item in self.credentials} != {"runtime", "operator"}:
                raise _invalid()
            for item in self.credentials:
                if (
                    type(item) is not CredentialCustody
                    or item.claim.intent_id != self.intent_id
                    or item.claim.target_digest != self.binding.identity.bootstrap_digest
                ):
                    raise _invalid()
            matches = False
            try:
                target = json.loads(self.destination)
                matches = type(target) is dict and all(
                    target.get(item.claim.role + "_secret_ref") == str(item.claim.secret_ref)
                    for item in self.credentials
                )
            except ValueError, TypeError, UnicodeError:
                pass
            if not matches:
                raise _invalid()
        if self.state == "planned" and any(item.state != "unentered" for item in self.credentials):
            raise _invalid()
        if self.state in {"credentials_verified", "storage_entered", "published"} and any(
            item.state != "verified" for item in self.credentials
        ):
            raise _invalid()

    @property
    def intent_id(self):
        return self.binding.initialization_id

    def to_payload(self):
        return {
            "binding": json.loads(self.binding.to_bytes()),
            "destination": None if self.destination is None else self.destination.decode("utf-8"),
            "credentials": [item.to_payload() for item in self.credentials],
            "state": self.state,
            "revision": self.revision,
        }

    @classmethod
    def from_payload(cls, value):
        if (
            type(value) is not dict
            or set(value) != {"binding", "destination", "credentials", "state", "revision"}
            or type(value["credentials"]) is not list
        ):
            raise _invalid()
        return cls(
            CoreStorageBinding(**value["binding"]),
            None if value["destination"] is None else value["destination"].encode("utf-8"),
            tuple(CredentialCustody.from_payload(item) for item in value["credentials"]),
            value["state"],
            value["revision"],
        )

    def advance(self, *, state: str | None = None, role: str | None = None, credential_state=None):
        target = self.state if state is None else state
        if target not in _TRANSITIONS[self.state]:
            raise _invalid()
        credentials = self.credentials
        if role is not None:
            if self.state in {"storage_entered", "published"}:
                raise _invalid()
            if role not in {item.claim.role for item in credentials}:
                raise _invalid()
            before = next(item for item in credentials if item.claim.role == role)
            if credential_state not in _CREDENTIAL_TRANSITIONS[before.state]:
                raise _invalid()
            if (self.state == "abandoned" and credential_state == "write_entered") or (
                credential_state in {"delete_entered", "deleted"} and target != "abandoned"
            ):
                raise _invalid()
            credentials = tuple(
                replace(item, state=credential_state) if item.claim.role == role else item
                for item in credentials
            )
        elif credential_state is not None:
            raise _invalid()
        return replace(self, state=target, credentials=credentials, revision=self.revision + 1)


@dataclass(frozen=True, slots=True)
class CoreSetupCustody:
    intents: tuple[CoreSetupIntent, ...] = ()

    def __post_init__(self):
        if (
            type(self.intents) is not tuple
            or len(self.intents) > MAX_SETUP_INTENTS
            or any(type(item) is not CoreSetupIntent for item in self.intents)
        ):
            raise _invalid()
        if (
            len({item.intent_id for item in self.intents}) != len(self.intents)
            or sum(item.state != "abandoned" for item in self.intents) > 1
        ):
            raise _invalid()

    @property
    def active(self):
        return next((item for item in self.intents if item.state != "abandoned"), None)

    def find(self, intent_id: str) -> CoreSetupIntent:
        for item in self.intents:
            if item.intent_id == intent_id:
                return item
        raise _invalid()

    def append(self, intent: CoreSetupIntent):
        if self.active is not None or intent.state != "planned" or intent.revision != 1:
            raise _invalid()
        # Only settled, never-adopted custody may free capacity; uncertainty is
        # not discarded to make another setup attempt appear possible.
        retained = tuple(
            item
            for item in self.intents
            if not (
                item.state == "abandoned"
                and all(secret.state in {"unentered", "deleted"} for secret in item.credentials)
            )
        )
        return CoreSetupCustody((*retained, intent))

    def replace(self, intent: CoreSetupIntent):
        before = self.find(intent.intent_id)
        if (
            intent.revision != before.revision + 1
            or before.binding != intent.binding
            or before.destination != intent.destination
            or tuple(item.claim for item in before.credentials)
            != tuple(item.claim for item in intent.credentials)
            or intent.state not in _TRANSITIONS[before.state]
        ):
            raise _invalid()
        for old, new in zip(before.credentials, intent.credentials, strict=True):
            if new.state not in _CREDENTIAL_TRANSITIONS[old.state]:
                raise _invalid()
            if old.state != new.state and (
                before.state in {"storage_entered", "published"}
                or (before.state == "abandoned" and new.state == "write_entered")
                or (new.state in {"delete_entered", "deleted"} and intent.state != "abandoned")
            ):
                raise _invalid()
        return CoreSetupCustody(
            tuple(intent if item.intent_id == intent.intent_id else item for item in self.intents)
        )

    def to_bytes(self):
        return (
            json.dumps(
                {"schema": _SCHEMA, "intents": [item.to_payload() for item in self.intents]},
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()

    @classmethod
    def from_bytes(cls, raw: bytes):
        try:
            value = json.loads(raw)
            if (
                type(value) is not dict
                or set(value) != {"schema", "intents"}
                or (value["schema"] != _SCHEMA or type(value["intents"]) is not list)
            ):
                raise _invalid()
            result = cls(tuple(CoreSetupIntent.from_payload(item) for item in value["intents"]))
            if result.to_bytes() != raw:
                raise _invalid()
            return result
        except TypeError, ValueError, AttributeError, KeyError, RecursionError:
            pass
        raise _invalid()


def read_setup_custody(home: Path) -> CoreSetupCustody:
    with _directory(home, create_lock=True) as directory:
        raw = _read_bytes(directory, SETUP_FILENAME, max_bytes=MAX_SETUP_BYTES)
    return CoreSetupCustody() if raw is None else CoreSetupCustody.from_bytes(raw)


def publish_setup_custody(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    before: CoreSetupCustody,
    after: CoreSetupCustody,
) -> None:
    require_storage_maintenance(custody, home)
    if type(before) is not CoreSetupCustody or type(after) is not CoreSetupCustody:
        raise _invalid()
    introduced = [
        item
        for item in after.intents
        if item.intent_id not in {old.intent_id for old in before.intents}
    ]
    if len(introduced) == 1:
        expected = before.append(introduced[0])
    elif not introduced:
        changed = [item for item in after.intents if item != before.find(item.intent_id)]
        if len(changed) != 1:
            raise _invalid()
        expected = before.replace(changed[0])
    else:
        raise _invalid()
    if expected != after:
        raise _invalid()
    with _directory(home, create_lock=True) as directory:
        raw = _read_bytes(directory, SETUP_FILENAME, max_bytes=MAX_SETUP_BYTES)
        current = CoreSetupCustody() if raw is None else CoreSetupCustody.from_bytes(raw)
        if current != before:
            raise _invalid()
        _publish_bytes(directory, SETUP_FILENAME, after.to_bytes(), max_bytes=MAX_SETUP_BYTES)
