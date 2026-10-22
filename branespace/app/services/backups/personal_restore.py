"""Explicit same-instance recovery, independent of managed-service membership."""

import os
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.backup_archive import read_retained_manifest, read_retention
from branespace.app.runtime.storage.backup_configuration import (
    current_configuration,
    verify_configuration,
)
from branespace.app.runtime.storage.backup_objects import restore_objects, verify_objects
from branespace.app.runtime.storage.selection import _selected_provider
from branespace.app.services.backups.personal import capture_personal_archive
from branespace.app.services.backups.restore_evidence import restore_artifacts
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.restore import (
    CoreRestoreIntent,
    enter_restore_replacement,
    list_restore_records,
    observe_restore_publication,
    prepare_restore_record,
    read_restore_record,
    require_closed_restore_record,
    settle_restore_record,
)
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageRecovery,
    CoreStorageUnavailable,
)


@contextmanager
def _owner(home, vault):
    home = resolve_home(home)
    with (
        personal_storage_maintenance(home) as custody,
        _owner_under_maintenance(home, custody, vault) as owner,
    ):
        yield owner


@contextmanager
def _owner_under_maintenance(home, custody, vault):
    require_storage_maintenance(custody, home)
    if os.name not in {"posix", "nt"}:
        raise CoreStorageUnavailable("Personal archive recovery is unsupported on this host.")
    selected = capture_settled_binding(home)
    provider = _selected_provider(selected, home, fresh=True)
    services = provider.compose(home, selected, vault)
    if services.backup is None or services.restoration is None:
        raise CoreStorageUnavailable("Selected storage has no personal recovery route yet.")
    binding = read_history_binding(home, selected.identity)
    if binding is None:
        raise CoreStorageUnavailable("Restore requires previously enrolled backup custody.")
    with exclusive_history(home, custody=custody, binding=binding) as anchor:
        yield home, selected, services, custody, anchor
        require_storage_maintenance(custody, home)


def _verify_configuration(home, selected, directory, manifest, recovery):
    archived = verify_configuration(directory, manifest.configuration, manifest.revision)
    current = current_configuration(home, selected)
    if recovery is not None:
        if recovery.source != manifest.revision or recovery.target != selected.admitted_revision:
            raise CoreStorageUnavailable("Restore configuration differs from its recovery route.")
        archived = replace(
            archived,
            binding=replace(
                archived.binding,
                artifact_digest=selected.artifact_digest,
                selection_revision=selected.selection_revision,
            ),
        )
    if archived != current:
        raise CoreStorageUnavailable("Restore configuration differs from this instance.")


def _verify(home, selected, restoration, directory, manifest, native_tool_directory):
    recovery = restoration.recovery_plan(
        source_revision=manifest.revision, fingerprint=manifest.fingerprint
    )
    _verify_configuration(home, selected, directory, manifest, recovery)
    read_retention(directory, manifest.retention)
    if (
        restoration.verify_backup(
            native_tool_directory=native_tool_directory,
            archive_path=directory / "core.dump",
            archive_digest=manifest.archive_digest,
            fingerprint=manifest.fingerprint,
            tool_version=manifest.tool_version,
            recovery=recovery,
        )
        != manifest.fingerprint
    ):
        raise CoreStorageUnavailable("Native backup verification differs from its manifest.")
    verify_objects(directory, manifest.objects)
    return recovery


def _plan(recovery):
    return None if recovery is None else recovery.plan


def _prepared_fingerprint(restoration, recovery, original, archive_path, native_tool_directory):
    actual = restoration.verify_recovery_preparation(
        native_tool_directory=native_tool_directory,
        archive_path=archive_path,
        fingerprint=original,
        recovery=recovery,
    )
    if (
        type(actual) is not CoreStorageFingerprint
        or actual.digest != recovery.prepared_fingerprint_digest
        or actual.migration_digest != recovery.migration_digest
        or (actual.history, actual.event_id, actual.event_sequence)
        != (original.history, original.event_id, original.event_sequence)
    ):
        raise CoreStorageUnavailable("Prepared recovery differs from its fixed source and route.")
    return actual


def _replacement_input(restoration, intent, backup, native_tool_directory):
    recovery = intent.recovery
    if recovery is None or not recovery.requires_preparation:
        return (
            Path(intent.backup_directory) / "core.dump",
            backup.fingerprint,
            backup.archive_digest,
            backup.tool_version,
        )
    path = Path(intent.safety_directory) / "prepared-core.dump"
    fingerprint = _prepared_fingerprint(
        restoration, recovery, backup.fingerprint, path, native_tool_directory
    )
    return path, fingerprint, recovery.prepared_archive_digest, recovery.prepared_tool_version


def verify_personal_backup(*, home, backup_directory, native_tool_directory=None, vault=None):
    """Verify a retained recovery point against this instance without replacing data."""
    home = resolve_home(home)
    with personal_storage_maintenance(home) as custody:
        return verify_personal_backup_under_maintenance(
            home=home,
            custody=custody,
            backup_directory=backup_directory,
            native_tool_directory=native_tool_directory,
            vault=vault,
        )


def verify_personal_backup_under_maintenance(
    *,
    home: Path,
    custody: StorageMaintenanceCustody,
    backup_directory: Path,
    native_tool_directory: Path | None = None,
    vault=None,
):
    """Verify without releasing the native owner's existing maintenance exclusion.

    This grants no restoration or schema update. The owner still requires an
    independently demonstrated recovery route for its exact update candidate.
    """
    with _owner_under_maintenance(home, custody, vault) as (home, selected, services, _, anchor):
        manifest = read_retained_manifest(backup_directory, anchor)
        _verify(
            home, selected, services.restoration, backup_directory, manifest, native_tool_directory
        )
        return manifest


def prepare_personal_restore(
    *,
    home,
    backup_directory,
    safety_directory,
    native_tool_directory=None,
    vault=None,
    clock=time.time,
):
    """Preserve the current tail and close runtime admission; do not replace data."""
    with _owner(home, vault) as (home, selected, services, custody, anchor):
        binding = anchor.binding
        state = anchor.inspect()
        if state.phase != "ready" or state.admission != binding.admission:
            raise CoreStorageUnavailable("An existing restore must be reconciled first.")
        backup = read_retained_manifest(backup_directory, anchor)
        recovery = _verify(
            home, selected, services.restoration, backup_directory, backup, native_tool_directory
        )
        safety, retention = capture_personal_archive(
            home=home,
            custody=custody,
            selected=selected,
            backup=services.backup,
            binding=binding,
            directory=safety_directory,
            native_tool_directory=native_tool_directory,
            boundary=(
                backup.fingerprint.history.history_id,
                backup.fingerprint.event_id,
                backup.fingerprint.event_sequence,
            ),
        )
        anchor.retain_backup(safety.receipt())
        _verify(
            home, selected, services.restoration, safety_directory, safety, native_tool_directory
        )
        if recovery is not None and recovery.requires_preparation:
            prepared_path = Path(safety_directory) / "prepared-core.dump"
            completed = services.restoration.prepare_recovery(
                native_tool_directory=native_tool_directory,
                archive_path=Path(backup_directory) / "core.dump",
                archive_digest=backup.archive_digest,
                fingerprint=backup.fingerprint,
                tool_version=backup.tool_version,
                recovery=recovery,
                prepared_archive_path=prepared_path,
            )
            if (
                type(completed) is not CoreStorageRecovery
                or completed.plan != recovery
                or not completed.prepared
            ):
                raise CoreStorageUnavailable(
                    "Native preparation differs from the declared recovery route."
                )
            _prepared_fingerprint(
                services.restoration,
                completed,
                backup.fingerprint,
                prepared_path,
                native_tool_directory,
            )
            recovery = completed
        intent = CoreRestoreIntent(
            str(uuid4()),
            binding.admission,
            0,  # Personal ownership has no managed namespace generation.
            backup.receipt(),
            backup.fingerprint.event_id,
            backup.fingerprint.event_sequence,
            str(backup_directory),
            str(safety_directory),
            safety.receipt().manifest_digest,
            retention.tail_digest,
            retention.review_digest,
            retention.exclusions_digest,
            str(uuid4()),
            int(clock()),
            recovery=recovery,
        )
        # Recheck the exact preserved head under native exclusion before closure.
        # Apply repeats this check, so any intervening write requires fresh review.
        with services.restoration.restoration(
            expected_fingerprint=safety.fingerprint, transition=intent.transition()
        ):
            record = prepare_restore_record(anchor, intent)
            anchor.close_admission(restore_id=intent.restore_id, intent_digest=intent.digest)
        return record


def inspect_personal_restore(*, home, restore_id=None, offset=0, limit=100, vault=None):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise CoreStorageUnavailable("Restore review pagination is invalid.")
    with _owner(home, vault) as (_, _, _, _, anchor):
        state = anchor.inspect()
        if restore_id is None:
            records = list_restore_records(anchor)
            return {
                "total": len(records),
                "entries": tuple(
                    {"restore_id": record.intent.restore_id, "phase": record.phase}
                    for record in records[offset : offset + limit]
                ),
                "next_offset": offset + limit if offset + limit < len(records) else None,
            }
        record = read_restore_record(anchor, restore_id)
        if record is None:
            raise CoreStorageUnavailable("Restore intent is unavailable.")
        _, _, retention = restore_artifacts(anchor, record.intent)
        entries = tuple(
            {"kind": "work", "fact": asdict(item)} for item in retention.review
        ) + tuple(
            {"kind": "permanent_deletion", "fact": asdict(item)} for item in retention.exclusions
        )
        return {
            "restore_id": restore_id,
            "phase": record.phase,
            "admission_matches": (state.restore_id, state.intent_digest)
            == (restore_id, record.intent.digest),
            "review_digest": record.intent.review_ack_digest,
            "event_count": retention.event_count,
            "total": len(entries),
            "entries": entries[offset : offset + limit],
            "next_offset": offset + limit if offset + limit < len(entries) else None,
            "acknowledgment": "Review only; prior work and uncertain effects are not rerun or undone.",
        }


def _finish(home, selected, services, anchor, intent, admission, backup, retention):
    services.restoration.verify_publication(admission, retention)
    _verify_configuration(home, selected, Path(intent.backup_directory), backup, intent.recovery)
    restore_objects(
        home,
        Path(intent.backup_directory),
        backup.objects,
        excluded_resources=tuple(item.deletion.conversation_id for item in retention.exclusions),
    )
    services.restoration.verify_publication(admission, retention)
    anchor.publish_admission(admission, restore_id=intent.restore_id, intent_digest=intent.digest)
    return settle_restore_record(anchor, intent, admission)


def apply_personal_restore(
    *, home, restore_id, review_digest, native_tool_directory=None, vault=None
):
    with _owner(home, vault) as (home, selected, services, _, anchor):
        record = read_restore_record(anchor, restore_id)
        if record is None or record.phase != "prepared":
            raise CoreStorageUnavailable(
                "Replacement was already entered; reconcile without replay."
            )
        intent = record.intent
        require_closed_restore_record(anchor, intent)
        if review_digest != intent.review_ack_digest:
            raise CoreStorageUnavailable("Acknowledge the complete exact restore review digest.")
        backup, safety, retention = restore_artifacts(anchor, intent)
        for directory, manifest in (
            (Path(intent.backup_directory), backup),
            (Path(intent.safety_directory), safety),
        ):
            recovery = _verify(
                home, selected, services.restoration, directory, manifest, native_tool_directory
            )
            if recovery != (_plan(intent.recovery) if manifest == backup else None):
                raise CoreStorageUnavailable("Restore recovery route changed after preparation.")
        archive_path, fingerprint, archive_digest, tool_version = _replacement_input(
            services.restoration, intent, backup, native_tool_directory
        )
        with services.restoration.restoration(
            expected_fingerprint=safety.fingerprint, transition=intent.transition()
        ) as lease:
            with lease.prepare_replacement(
                native_tool_directory=native_tool_directory,
                archive_path=archive_path,
                archive_digest=archive_digest,
                fingerprint=fingerprint,
                tool_version=tool_version,
            ) as prepared:
                enter_restore_replacement(anchor, intent)
                prepared.replace()
            admission = lease.publish_history(intent.transition(), retention)
            observe_restore_publication(anchor, intent, admission)
        return _finish(home, selected, services, anchor, intent, admission, backup, retention)


def reconcile_personal_restore(*, home, restore_id, native_tool_directory=None, vault=None):
    """Observe one exact prior attempt; never dispatch or retry native replacement."""
    with _owner(home, vault) as (home, selected, services, _, anchor):
        record = read_restore_record(anchor, restore_id)
        if record is None or record.phase == "prepared":
            raise CoreStorageUnavailable(
                "Review and explicitly apply the prepared restoration first."
            )
        intent = record.intent
        backup, _, retention = restore_artifacts(anchor, intent)
        if services.restoration.recovery_plan(
            source_revision=backup.revision, fingerprint=backup.fingerprint
        ) != _plan(intent.recovery):
            raise CoreStorageUnavailable("Restore provider artifact changed.")
        transition = intent.transition()
        current = services.restoration.current_history(transition=transition)
        if current.transition_digest == transition.digest:
            services.restoration.verify_publication(current, retention)
            if anchor.inspect().phase == "ready":
                # Files and canonical history were completed before admission.
                # Lost final acknowledgment cannot authorize their replay.
                return settle_restore_record(anchor, intent, current)
            observe_restore_publication(anchor, intent, current)
        elif current == backup.fingerprint.history and record.phase == "entered":
            require_closed_restore_record(anchor, intent)
            _, fingerprint, _, _ = _replacement_input(
                services.restoration, intent, backup, native_tool_directory
            )
            with services.restoration.restoration(
                expected_fingerprint=fingerprint, transition=transition
            ) as lease:
                lease.confirm_replacement(fingerprint)
                current = lease.publish_history(transition, retention)
                observe_restore_publication(anchor, intent, current)
        else:
            raise CoreStorageUnavailable(
                "Replacement is unconfirmed; recovery stays closed without retry."
            )
        return _finish(home, selected, services, anchor, intent, current, backup, retention)
