"""Protected fixed restore intent and irreversible replacement-entry observation."""

from dataclasses import asdict, dataclass, replace
from pathlib import Path

from branespace.bootstrap.storage.files import _publish_bytes, _read_bytes
from branespace.bootstrap.storage.history import (
    CoreHistoryBinding,
    HistoryAnchorLease,
    RetainedCoreBackup,
    _admission,
    _bytes,
    _payload,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageRecovery,
    CoreStorageUnavailable,
    storage_payload_digest,
)


@dataclass(frozen=True, slots=True)
class CoreRestoreIntent:
    restore_id: str
    departed: CoreHistoryAdmission
    departed_generation: int
    backup: RetainedCoreBackup
    backup_event_id: str
    backup_event_sequence: int
    backup_directory: str
    safety_directory: str
    safety_manifest_digest: str
    tail_digest: str
    review_digest: str
    exclusions_digest: str
    history_id: str
    cutover_iat: int
    schema: int = 1
    recovery: CoreStorageRecovery | None = None

    def __post_init__(self):
        if (
            type(self.departed) is not CoreHistoryAdmission
            or type(self.backup) is not RetainedCoreBackup
            or type(self.schema) is not int
            or self.schema != 1
        ):
            raise CoreStorageUnavailable("Restore intent is invalid.")
        if (self.departed.identity, self.departed.anchor_id, self.departed.anchor_digest) != (
            self.backup.admission.identity,
            self.backup.admission.anchor_id,
            self.backup.admission.anchor_digest,
        ):
            raise CoreStorageUnavailable("Restore backup belongs to another deployment.")
        for value in (self.backup_directory, self.safety_directory):
            if type(value) is not str or not Path(value).is_absolute() or len(value) > 4096:
                raise CoreStorageUnavailable("Restore artifact path is invalid.")
        if self.backup_directory == self.safety_directory:
            raise CoreStorageUnavailable("Restore safety archive must be separate.")
        if self.restore_id == self.backup.backup_id:
            raise CoreStorageUnavailable("Restore cannot reuse a backup identity.")
        # Validate every canonical transition field through its existing domain owner.
        self.transition()
        if (
            type(self.safety_manifest_digest) is not str
            or len(self.safety_manifest_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.safety_manifest_digest)
        ):
            raise CoreStorageUnavailable("Restore safety archive digest is invalid.")

    @property
    def digest(self):
        return storage_payload_digest(asdict(self))

    @property
    def review_ack_digest(self):
        """Acknowledgment binds the complete work, exclusion and fixed-target evidence."""
        return storage_payload_digest(
            {
                "intent_digest": self.digest,
                "tail_digest": self.tail_digest,
                "review_digest": self.review_digest,
                "exclusions_digest": self.exclusions_digest,
            }
        )

    def transition(self):
        return CoreHistoryTransition(
            identity=self.departed.identity,
            restore_id=self.restore_id,
            intent_digest=self.digest,
            departed_history_id=self.departed.history_id,
            departed_generation=self.departed_generation,
            backup_history_id=self.backup.admission.history_id,
            backup_event_id=self.backup_event_id,
            backup_event_sequence=self.backup_event_sequence,
            history_id=self.history_id,
            cutover_iat=self.cutover_iat,
            backup_digest=self.backup.archive_digest,
            fingerprint_digest=self.backup.fingerprint_digest,
            tail_digest=self.tail_digest,
            review_digest=self.review_digest,
            exclusions_digest=self.exclusions_digest,
            anchor_id=self.departed.anchor_id,
            anchor_digest=self.departed.anchor_digest,
            recovery=self.recovery,
        )


@dataclass(frozen=True, slots=True)
class CoreRestoreRecord:
    intent: CoreRestoreIntent
    phase: str
    admission: CoreHistoryAdmission | None = None

    def __post_init__(self):
        if type(self.intent) is not CoreRestoreIntent or self.phase not in {
            "prepared",
            "entered",
            "published",
            "settled",
        }:
            raise CoreStorageUnavailable("Restore observation is invalid.")
        if self.phase in {"prepared", "entered"}:
            if self.admission is not None:
                raise CoreStorageUnavailable("Restore publication has not been observed.")
        elif type(
            self.admission
        ) is not CoreHistoryAdmission or self.admission != self.intent.transition().admission(
            self.admission.transition_event_id, self.admission.transition_sequence
        ):
            raise CoreStorageUnavailable("Restore publication differs from its fixed intent.")


def _filename(restore_id):
    from uuid import UUID

    try:
        if type(restore_id) is not str or str(UUID(restore_id)) != restore_id:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise CoreStorageUnavailable("Restore identity is invalid.") from None
    return f"restore-{restore_id}.json"


def read_restore_record(lease: HistoryAnchorLease, restore_id: str):
    lease._require()
    raw = _read_bytes(lease._directory, _filename(restore_id), max_bytes=32768)
    if raw is None:
        return None
    try:
        value = _payload(raw)
        intent, backup = value["intent"], value["intent"]["backup"]
        intent = CoreRestoreIntent(
            **{
                **intent,
                "departed": _admission(intent["departed"]),
                "recovery": (
                    None
                    if intent.get("recovery") is None
                    else CoreStorageRecovery.from_payload(intent["recovery"])
                ),
                "backup": RetainedCoreBackup(
                    **{**backup, "admission": _admission(backup["admission"])}
                ),
            }
        )
        record = CoreRestoreRecord(
            **{
                **value,
                "intent": intent,
                "admission": None if value["admission"] is None else _admission(value["admission"]),
            }
        )
        CoreHistoryBinding(lease.binding.descriptor, record.intent.departed)
        if record.intent.restore_id != restore_id:
            raise ValueError
        return record
    except KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("Protected restore observation is invalid.") from None


def list_restore_records(lease: HistoryAnchorLease):
    """Discover lost response identities without admitting any saved preparation."""
    lease._require()
    names = []
    from branespace.bootstrap.storage.history_files import anchor_names

    for name in anchor_names(lease._directory):
        if name.startswith("restore-") and name.endswith(".json"):
            names.append(name[8:-5])
            if len(names) > 1000:
                raise CoreStorageUnavailable("Restore intent inventory exceeds its bound.")
    records = tuple(read_restore_record(lease, name) for name in sorted(names))
    if any(record is None for record in records):
        raise CoreStorageUnavailable("Restore intent inventory changed.")
    return records


def prepare_restore_record(lease: HistoryAnchorLease, intent: CoreRestoreIntent):
    """Persist the complete fixed plan before closing admission; never dispatch replacement."""
    state = lease.inspect()
    if state.phase != "ready" or state.admission != intent.departed:
        raise CoreStorageUnavailable("Restore must capture the exact current admitted history.")
    if lease.retained_backup(intent.backup.backup_id) != intent.backup:
        raise CoreStorageUnavailable("Backup has no matching independently retained provenance.")
    previous = read_restore_record(lease, intent.restore_id)
    record = CoreRestoreRecord(intent, "prepared")
    if previous is not None:
        if previous != record:
            raise CoreStorageUnavailable("Restore identity already has different custody.")
        return previous
    _publish_bytes(lease._directory, _filename(intent.restore_id), _bytes(record), max_bytes=32768)
    return record


def require_closed_restore_record(lease, intent):
    """Require admission before a native transition, not just before replacement."""
    state = lease.inspect()
    if state.phase != "closed" or (state.restore_id, state.intent_digest) != (
        intent.restore_id,
        intent.digest,
    ):
        raise CoreStorageUnavailable("Restore observation requires its exact closed admission.")
    record = read_restore_record(lease, intent.restore_id)
    if record is None or record.intent != intent:
        raise CoreStorageUnavailable("Restore fixed intent is missing or has changed.")
    return record


def enter_restore_replacement(lease: HistoryAnchorLease, intent: CoreRestoreIntent):
    record = require_closed_restore_record(lease, intent)
    if record.phase != "prepared":
        raise CoreStorageUnavailable("Replacement was already entered; reconcile without replay.")
    entered = replace(record, phase="entered")
    _publish_bytes(lease._directory, _filename(intent.restore_id), _bytes(entered), max_bytes=32768)
    return entered


def observe_restore_publication(lease, intent, admission):
    """Readback may record the same committed receipt after an unacknowledged write."""
    record = require_closed_restore_record(lease, intent)
    if record.phase not in {"entered", "published"}:
        raise CoreStorageUnavailable("Restore replacement has not been entered.")
    published = CoreRestoreRecord(intent, "published", admission)
    if record.phase == "published" and record != published:
        raise CoreStorageUnavailable("Restore has a different canonical publication.")
    _publish_bytes(
        lease._directory, _filename(intent.restore_id), _bytes(published), max_bytes=32768
    )
    return published


def settle_restore_record(lease, intent, admission):
    state = lease.inspect()
    if (
        state.phase != "ready"
        or state.admission != admission
        or (state.restore_id, state.intent_digest) != (intent.restore_id, intent.digest)
    ):
        raise CoreStorageUnavailable("Restore admission is not settled.")
    record = read_restore_record(lease, intent.restore_id)
    expected = CoreRestoreRecord(intent, "published", admission)
    settled = replace(expected, phase="settled")
    if record not in {expected, settled}:
        raise CoreStorageUnavailable("Restore publication is not confirmed.")
    _publish_bytes(lease._directory, _filename(intent.restore_id), _bytes(settled), max_bytes=32768)
    return settled
