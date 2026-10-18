"""Exact retained backup and current-tail evidence shared by native restore owners."""

from pathlib import Path

from branespace.app.runtime.storage.backup_archive import read_retained_manifest, read_retention
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def restore_artifacts(anchor, intent):
    backup = read_retained_manifest(Path(intent.backup_directory), anchor)
    safety = read_retained_manifest(Path(intent.safety_directory), anchor)
    retention = read_retention(Path(intent.safety_directory), safety.retention)
    if (
        backup.receipt() != intent.backup
        or safety.receipt().manifest_digest != intent.safety_manifest_digest
        or safety.fingerprint.history != intent.departed
        or retention.history != intent.departed
        or (retention.head_event_id, retention.head_sequence)
        != (safety.fingerprint.event_id, safety.fingerprint.event_sequence)
        or (retention.backup_history_id, retention.backup_event_id, retention.backup_event_sequence)
        != (
            backup.fingerprint.history.history_id,
            intent.backup_event_id,
            intent.backup_event_sequence,
        )
        or (retention.tail_digest, retention.review_digest, retention.exclusions_digest)
        != (intent.tail_digest, intent.review_digest, intent.exclusions_digest)
    ):
        raise CoreStorageUnavailable("Restore evidence differs from its fixed intent.")
    return backup, safety, retention
