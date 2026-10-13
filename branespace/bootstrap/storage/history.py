"""Explicit external history admission, independent of replaceable Core data."""

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import UUID, uuid4

from branespace.bootstrap.storage.files import _directory, _publish_bytes, _read_bytes
from branespace.bootstrap.storage.history_files import anchor_directory, require_external_directory
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
    storage_payload_digest,
)

_HOME_FILE = "core-history.json"
_DESCRIPTOR_FILE = "anchor.json"
_STATE_FILE = "history.json"
_LEASE_KEY = object()


def _bytes(value) -> bytes:
    return json.dumps(
        asdict(value), sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def _payload(raw: bytes) -> dict:
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    try:
        result = json.loads(raw, object_pairs_hook=pairs)
        if type(result) is not dict:
            raise ValueError
        return result
    except ValueError, TypeError, UnicodeError:
        raise CoreStorageUnavailable("History admission record is invalid.") from None


def _admission(value):
    if type(value) is not dict or type(value.get("identity")) is not dict:
        raise CoreStorageUnavailable("History admission record is invalid.")
    return CoreHistoryAdmission(**{**value, "identity": CoreStoreIdentity(**value["identity"])})


@dataclass(frozen=True, slots=True)
class HistoryAnchorDescriptor:
    identity: CoreStoreIdentity
    anchor_id: str
    home: str
    directory: str
    schema: int = 1

    def __post_init__(self):
        if self.schema != 1 or type(self.schema) is not int:
            raise CoreStorageUnavailable("History admission descriptor is invalid.")
        CoreAnchorEnrollment(self.identity, self.anchor_id, "0" * 64)
        for value in (self.home, self.directory):
            if type(value) is not str or not Path(value).is_absolute() or len(value) > 4096:
                raise CoreStorageUnavailable("History admission descriptor is invalid.")

    @property
    def enrollment(self):
        return CoreAnchorEnrollment(
            self.identity, self.anchor_id, storage_payload_digest(asdict(self))
        )

    def initial_admission(self):
        value = self.enrollment
        return CoreHistoryAdmission(
            value.identity,
            value.identity.history_id,
            anchor_id=value.anchor_id,
            anchor_digest=value.anchor_digest,
        )


@dataclass(frozen=True, slots=True)
class CoreHistoryBinding:
    descriptor: HistoryAnchorDescriptor
    admission: CoreHistoryAdmission
    schema: int = 1

    def __post_init__(self):
        if type(self.schema) is not int or self.schema != 1:
            raise CoreStorageUnavailable("History admission binding is invalid.")
        if (
            type(self.descriptor) is not HistoryAnchorDescriptor
            or type(self.admission) is not CoreHistoryAdmission
        ):
            raise CoreStorageUnavailable("History admission binding is invalid.")
        enrollment = self.descriptor.enrollment
        if (self.admission.identity, self.admission.anchor_id, self.admission.anchor_digest) != (
            enrollment.identity,
            enrollment.anchor_id,
            enrollment.anchor_digest,
        ):
            raise CoreStorageUnavailable("History admission binding differs from its anchor.")


@dataclass(frozen=True, slots=True)
class HistoryAnchorState:
    admission: CoreHistoryAdmission
    revision: int
    phase: str
    restore_id: str | None = None
    intent_digest: str | None = None
    schema: int = 1

    def __post_init__(self):
        if (
            type(self.admission) is not CoreHistoryAdmission
            or self.admission.anchor_id is None
            or type(self.revision) is not int
            or not 1 <= self.revision < 2**63
            or type(self.schema) is not int
            or self.schema != 1
            or self.phase not in {"enrolling", "ready", "closed"}
        ):
            raise CoreStorageUnavailable("History admission state is invalid.")
        if (self.restore_id is None) != (self.intent_digest is None):
            raise CoreStorageUnavailable("History restore intent is incomplete.")
        if self.restore_id is not None:
            try:
                if str(UUID(self.restore_id)) != self.restore_id:
                    raise ValueError
            except ValueError, TypeError, AttributeError:
                raise CoreStorageUnavailable("History restore identity is invalid.") from None
            CoreAnchorEnrollment(self.admission.identity, self.restore_id, self.intent_digest)
        if (self.phase == "closed" and self.restore_id is None) or (
            self.phase == "enrolling" and (self.restore_id is not None or self.revision != 1)
        ):
            raise CoreStorageUnavailable("History admission phase is inconsistent.")


@dataclass(frozen=True, slots=True)
class RetainedCoreBackup:
    """Owner-retained provenance; an editable archive manifest cannot authenticate itself."""

    backup_id: str
    admission: CoreHistoryAdmission
    manifest_digest: str
    archive_digest: str
    fingerprint_digest: str

    def __post_init__(self):
        if type(self.admission) is not CoreHistoryAdmission or self.admission.anchor_id is None:
            raise CoreStorageUnavailable("Backup history admission is invalid.")
        for digest in (self.manifest_digest, self.archive_digest, self.fingerprint_digest):
            CoreAnchorEnrollment(self.admission.identity, self.backup_id, digest)


def _backup_filename(backup_id):
    try:
        if type(backup_id) is not str or str(UUID(backup_id)) != backup_id:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise CoreStorageUnavailable("Backup identity is invalid.") from None
    return f"backup-{backup_id}.json"


def _descriptor(value):
    return HistoryAnchorDescriptor(**{**value, "identity": CoreStoreIdentity(**value["identity"])})


def _read_binding(directory):
    raw = _read_bytes(directory, _HOME_FILE, max_bytes=16384)
    if raw is None:
        return None
    try:
        data = _payload(raw)
        return CoreHistoryBinding(
            **{
                **data,
                "descriptor": _descriptor(data["descriptor"]),
                "admission": _admission(data["admission"]),
            }
        )
    except KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("History admission binding is invalid.") from None


def read_history_binding(home: Path, identity: CoreStoreIdentity) -> CoreHistoryBinding | None:
    with _directory(home) as directory:
        binding = _read_binding(directory)
    if binding is not None and (
        binding.descriptor.home != str(home) or binding.admission.identity != identity
    ):
        raise CoreStorageUnavailable("History admission belongs to another Core home.")
    return binding


def _read_state(directory, descriptor):
    try:
        raw_descriptor = _read_bytes(directory, _DESCRIPTOR_FILE, max_bytes=16384)
        raw_state = _read_bytes(directory, _STATE_FILE, max_bytes=16384)
        if raw_descriptor != _bytes(descriptor) or raw_state is None:
            raise CoreStorageUnavailable("History anchor is missing or has changed.")
        value = _payload(raw_state)
        state = HistoryAnchorState(**{**value, "admission": _admission(value["admission"])})
        CoreHistoryBinding(descriptor, state.admission)
        return state
    except KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("History anchor state is invalid.") from None


@contextmanager
def admitted_history(binding: CoreHistoryBinding):
    """Shared custody fences existing consumers before restore can enter replacement."""
    home, path = Path(binding.descriptor.home), Path(binding.descriptor.directory)
    with anchor_directory(home, path, exclusive=False) as directory:
        state = _read_state(directory, binding.descriptor)
        if state.phase != "ready" or state.admission != binding.admission:
            raise CoreStorageUnavailable("Core history requires explicit restore settlement.")
        if read_history_binding(home, binding.admission.identity) != binding:
            raise CoreStorageUnavailable("Core history admission changed.")
        yield binding.admission


def stage_history_anchor(home: Path, *, custody, identity: CoreStoreIdentity, directory: Path):
    """Persist exact enrollment intent before publishing its canonical native marker."""
    require_storage_maintenance(custody, home)
    if directory == home or directory.is_relative_to(home) or home.is_relative_to(directory):
        raise CoreStorageUnavailable("History admission must be outside the Core home.")
    with anchor_directory(home, directory, exclusive=True, create=True) as external:
        raw = _read_bytes(external, _DESCRIPTOR_FILE, max_bytes=16384)
        if raw is None:
            if _read_bytes(external, _STATE_FILE, max_bytes=16384) is not None:
                raise CoreStorageUnavailable("History anchor enrollment is inconsistent.")
            descriptor = HistoryAnchorDescriptor(identity, str(uuid4()), str(home), str(directory))
            _publish_bytes(external, _DESCRIPTOR_FILE, _bytes(descriptor), max_bytes=16384)
        else:
            try:
                descriptor = _descriptor(_payload(raw))
            except KeyError, TypeError, ValueError:
                raise CoreStorageUnavailable("History anchor descriptor is invalid.") from None
        if (descriptor.identity, descriptor.home, descriptor.directory) != (
            identity,
            str(home),
            str(directory),
        ):
            raise CoreStorageUnavailable("History anchor belongs to another deployment.")
        binding = CoreHistoryBinding(descriptor, descriptor.initial_admission())
        if _read_bytes(external, _STATE_FILE, max_bytes=16384) is None:
            _publish_bytes(
                external,
                _STATE_FILE,
                _bytes(HistoryAnchorState(binding.admission, 1, "enrolling")),
                max_bytes=16384,
            )
        state = _read_state(external, descriptor)
        if state.admission != binding.admission or state.phase not in {"enrolling", "ready"}:
            raise CoreStorageUnavailable("History anchor is already in use.")
        with _directory(home) as local:
            existing = _read_binding(local)
            if existing is None:
                _publish_bytes(local, _HOME_FILE, _bytes(binding), max_bytes=16384)
            elif existing != binding:
                raise CoreStorageUnavailable("Core home already has a different history anchor.")
        return binding


class HistoryAnchorLease:
    """Same-thread exclusive external owner; it never authorizes native data changes."""

    def __init__(self, home, binding, directory, *, _key):
        if _key is not _LEASE_KEY:
            raise CoreStorageUnavailable("History restoration custody is unavailable.")
        self.home, self.binding, self._directory = home, binding, directory
        self._owner = (os.getpid(), threading.get_ident())
        self._active = True

    def _require(self):
        if not self._active or self._owner != (os.getpid(), threading.get_ident()):
            raise CoreStorageUnavailable("History restoration custody is unavailable.")

    def inspect(self):
        self._require()
        return _read_state(self._directory, self.binding.descriptor)

    def retained_backup(self, backup_id: str) -> RetainedCoreBackup | None:
        self._require()
        raw = _read_bytes(self._directory, _backup_filename(backup_id), max_bytes=16384)
        if raw is None:
            return None
        try:
            data = _payload(raw)
            receipt = RetainedCoreBackup(**{**data, "admission": _admission(data["admission"])})
            CoreHistoryBinding(self.binding.descriptor, receipt.admission)
            if receipt.backup_id != backup_id:
                raise ValueError
            return receipt
        except KeyError, ValueError, TypeError:
            raise CoreStorageUnavailable("Retained backup provenance is invalid.") from None

    def retain_backup(self, receipt: RetainedCoreBackup) -> RetainedCoreBackup:
        state = self.inspect()
        if (
            type(receipt) is not RetainedCoreBackup
            or state.phase != "ready"
            or receipt.admission != state.admission
        ):
            raise CoreStorageUnavailable("Backup must capture the exact admitted current history.")
        existing = self.retained_backup(receipt.backup_id)
        if existing is not None:
            if existing != receipt:
                raise CoreStorageUnavailable("Backup identity already has different provenance.")
            return existing
        _publish_bytes(
            self._directory, _backup_filename(receipt.backup_id), _bytes(receipt), max_bytes=16384
        )
        return receipt

    def close_admission(self, *, restore_id: str, intent_digest: str):
        state = self.inspect()
        if state.phase == "closed":
            if (state.restore_id, state.intent_digest) != (restore_id, intent_digest):
                raise CoreStorageUnavailable("Another restoration is unresolved.")
            return state
        if state.phase != "ready" or state.admission != self.binding.admission:
            raise CoreStorageUnavailable("History enrollment must be settled before restoration.")
        closed = replace(
            state,
            revision=state.revision + 1,
            phase="closed",
            restore_id=restore_id,
            intent_digest=intent_digest,
        )
        _publish_bytes(self._directory, _STATE_FILE, _bytes(closed), max_bytes=16384)
        return closed

    def publish_admission(
        self, admission: CoreHistoryAdmission, *, restore_id=None, intent_digest=None
    ):
        """Caller has read back the canonical native receipt under native exclusion."""
        state = self.inspect()
        binding = CoreHistoryBinding(self.binding.descriptor, admission)
        if state.phase == "enrolling":
            if (
                admission != self.binding.descriptor.initial_admission()
                or restore_id is not None
                or intent_digest is not None
            ):
                raise CoreStorageUnavailable("History enrollment settlement is inconsistent.")
        elif state.phase == "closed":
            if (state.restore_id, state.intent_digest) != (
                restore_id,
                intent_digest,
            ) or admission.history_id == state.admission.history_id:
                raise CoreStorageUnavailable("History restore settlement is inconsistent.")
        elif state.admission != admission or (state.restore_id, state.intent_digest) != (
            restore_id,
            intent_digest,
        ):
            raise CoreStorageUnavailable("History admission is already settled differently.")
        with _directory(self.home) as local:
            prior = _read_binding(local)
            if prior not in {self.binding, binding}:
                raise CoreStorageUnavailable("Core history publication changed.")
            if prior != binding:
                _publish_bytes(local, _HOME_FILE, _bytes(binding), max_bytes=16384)
        ready = replace(
            state,
            admission=admission,
            revision=state.revision + (state.phase != "ready"),
            phase="ready",
        )
        _publish_bytes(self._directory, _STATE_FILE, _bytes(ready), max_bytes=16384)
        self.binding = binding
        return binding


@contextmanager
def exclusive_history(home: Path, *, custody, binding: CoreHistoryBinding):
    require_storage_maintenance(custody, home)
    if read_history_binding(home, binding.admission.identity) != binding:
        raise CoreStorageUnavailable("Core history binding changed before restoration.")
    path = Path(binding.descriptor.directory)
    require_external_directory(home, path)
    with anchor_directory(home, path, exclusive=True) as directory:
        lease = HistoryAnchorLease(home, binding, directory, _key=_LEASE_KEY)
        try:
            lease.inspect()
            yield lease
        finally:
            lease._active = False
