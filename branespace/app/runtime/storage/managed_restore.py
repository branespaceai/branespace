"""Captain-owned same-deployment backup and restoration composition."""

import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.managed_service.configuration import load_service_configuration
from branespace.app.services.backups.restore_evidence import restore_artifacts as _artifacts
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.history import (
    CoreHistoryBinding,
    exclusive_history,
    stage_history_anchor,
)
from branespace.bootstrap.storage.maintenance import require_settled_maintenance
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
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import (
    NamespaceAdmissionError,
    NamespaceStamp,
)

from .backup_archive import (
    create_archive_directory,
    prepare_backup_manifest,
    publish_manifest,
    read_retained_manifest,
)
from .backup_objects import restore_objects
from .managed import _compose, _managed_selection
from .selection import close_selected_storage


@contextmanager
def _captain(home, configuration_file, vault):
    # This authority is the protected local operator configuration and native
    # credential, independent of any restored account or permission record.
    load_service_configuration(configuration_file)
    home = resolve_home(home)
    with personal_storage_maintenance(home) as custody:
        _, binding = read_bindings(home)
        if binding is None:
            raise CoreStorageUnavailable("Restoration requires an initialized selected Core.")
        _managed_selection(binding, home)
        require_settled_maintenance(home, binding)
        selected = _compose(
            home, binding, default_secret_vault_registry() if vault is None else vault
        )
        with selected:
            yield selected, custody


def _drained(namespace):
    stamp, phase = namespace.inspect()
    if phase != "draining":
        raise CoreStorageUnavailable(
            "Explicitly drain and stop the managed service before backup or restore."
        )
    return stamp


def _enroll(selected, custody, admission_directory):
    try:
        binding = selected.history_binding
        if binding is None:
            if admission_directory is None:
                raise CoreStorageUnavailable(
                    "First backup requires an independent admission directory."
                )
            _drained(selected.restoration_storage())
            binding = stage_history_anchor(
                selected.home,
                custody=custody,
                identity=selected.identity,
                directory=admission_directory,
            )
            selected = selected.with_history(binding)
        elif (
            admission_directory is not None
            and str(admission_directory) != binding.descriptor.directory
        ):
            raise CoreStorageUnavailable("Backup must use the enrolled admission directory.")
        with exclusive_history(selected.home, custody=custody, binding=binding) as anchor:
            state = anchor.inspect()
            if state.phase == "enrolling":
                # Only these two predetermined initial pins are eligible for first
                # enrollment/readback; native state cannot choose a new identity.
                with replace(selected, history_binding=None) as initial:
                    try:
                        departed = _drained(initial.restoration_storage())
                    except CoreStorageUnavailable, NamespaceAdmissionError:
                        departed = _drained(selected.restoration_storage())
                admission = selected.restoration_storage().enroll_anchor(
                    binding.descriptor.enrollment, departed=departed
                )
                binding = anchor.publish_admission(admission)
                selected = selected.with_history(binding)
            elif state.phase != "ready":
                raise CoreStorageUnavailable("An unresolved restore must be reconciled first.")
        return selected
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise


def _capture_archive(selected, captured, directory, *, boundary=None):
    manifest, retention = prepare_backup_manifest(
        home=selected.home,
        revision=selected.binding.admitted_revision,
        history=selected.history_binding.admission,
        captured=captured,
        directory=directory,
        boundary=boundary,
    )
    publish_manifest(directory, manifest)
    return manifest, retention


def create_managed_backup(
    *,
    home: Path,
    configuration_file: Path,
    directory: Path,
    native_tool_directory: Path | None = None,
    admission_directory: Path | None = None,
    vault=None,
):
    with (
        _captain(home, configuration_file, vault) as (selected, custody),
        _enroll(selected, custody, admission_directory) as selected,
    ):
        binding = selected.history_binding
        with exclusive_history(selected.home, custody=custody, binding=binding) as anchor:
            namespace = selected.restoration_storage()
            departed = _drained(namespace)
            create_archive_directory(directory, selected.home, Path(binding.descriptor.directory))
            with namespace.capture(
                expected_history=binding.admission,
                departed=departed,
                native_tool_directory=native_tool_directory,
                archive_path=directory / "core.dump",
            ) as captured:
                manifest, _ = _capture_archive(selected, captured, directory)
            anchor.retain_backup(manifest.receipt())
            return manifest


def inspect_managed_restore(
    *,
    home: Path,
    configuration_file: Path,
    restore_id: str | None = None,
    offset: int = 0,
    limit: int = 100,
    vault=None,
):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise CoreStorageUnavailable("Restore review pagination is invalid.")
    with _captain(home, configuration_file, vault) as (selected, custody):
        if selected.history_binding is None:
            raise CoreStorageUnavailable("Core has no enrolled history admission.")
        with exclusive_history(
            selected.home, custody=custody, binding=selected.history_binding
        ) as anchor:
            state = anchor.inspect()
            if restore_id is None:
                records = list_restore_records(anchor)
                return {
                    "total": len(records),
                    "offset": offset,
                    "entries": tuple(
                        {
                            "restore_id": item.intent.restore_id,
                            "phase": item.phase,
                            "admission_matches": (state.restore_id, state.intent_digest)
                            == (item.intent.restore_id, item.intent.digest),
                            "replacement_entered": item.phase != "prepared",
                        }
                        for item in records[offset : offset + limit]
                    ),
                    "next_offset": offset + limit if offset + limit < len(records) else None,
                    "unadmitted_preparation": (
                        "A prepared intent without matching admission cannot apply; "
                        "explicitly prepare a fresh safety capture."
                    ),
                }
            record = read_restore_record(anchor, restore_id)
            if record is None:
                raise CoreStorageUnavailable("Restore intent is unavailable.")
            _, _, retention = _artifacts(anchor, record.intent)
            entries = tuple(
                {"kind": "work", "fact": asdict(item)} for item in retention.review
            ) + tuple(
                {"kind": "permanent_deletion", "fact": asdict(item)}
                for item in retention.exclusions
            )
            return {
                "restore_id": restore_id,
                "phase": record.phase,
                "admission_matches": (state.restore_id, state.intent_digest)
                == (record.intent.restore_id, record.intent.digest),
                "store_id": record.intent.departed.identity.store_id,
                "departed_history_id": record.intent.departed.history_id,
                "new_history_id": record.intent.history_id,
                "review_digest": record.intent.review_ack_digest,
                "event_count": retention.event_count,
                "total": len(entries),
                "offset": offset,
                "entries": entries[offset : offset + limit],
                "next_offset": offset + limit if offset + limit < len(entries) else None,
                "acknowledgment": "Review only; retained work and unknown outcomes are not resolved or retried.",
            }


def prepare_managed_restore(
    *,
    home: Path,
    configuration_file: Path,
    backup_directory: Path,
    safety_directory: Path,
    native_tool_directory: Path | None = None,
    vault=None,
    clock=time.time,
):
    with _captain(home, configuration_file, vault) as (selected, custody):
        binding = selected.history_binding
        if binding is None:
            raise CoreStorageUnavailable("Restore requires previously enrolled backup custody.")
        with exclusive_history(selected.home, custody=custody, binding=binding) as anchor:
            state = anchor.inspect()
            if state.phase != "ready":
                raise CoreStorageUnavailable("An existing restore must be reconciled first.")
            backup = read_retained_manifest(backup_directory, anchor)
            if backup.revision != selected.binding.admitted_revision:
                raise CoreStorageUnavailable(
                    "Restore supports only the exact current provider artifact."
                )
            namespace = selected.restoration_storage()
            departed = _drained(namespace)
            create_archive_directory(
                safety_directory, selected.home, Path(binding.descriptor.directory)
            )
            boundary = (
                backup.fingerprint.history.history_id,
                backup.fingerprint.event_id,
                backup.fingerprint.event_sequence,
            )
            with namespace.capture(
                expected_history=binding.admission,
                departed=departed,
                native_tool_directory=native_tool_directory,
                archive_path=safety_directory / "core.dump",
                boundary=boundary,
            ) as captured:
                safety, retention = _capture_archive(
                    selected, captured, safety_directory, boundary=boundary
                )
                anchor.retain_backup(safety.receipt())
                # Closure is the recognized cutover. This value is never moved
                # forward during apply/reconcile or claimed to prove interactive login.
                cutoff = int(clock())
                intent = CoreRestoreIntent(
                    str(uuid4()),
                    binding.admission,
                    departed.generation,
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
                    cutoff,
                )
                record = prepare_restore_record(anchor, intent)
                anchor.close_admission(restore_id=intent.restore_id, intent_digest=intent.digest)
            return record


def _candidate(selected, intent):
    current = selected.restoration_storage().current_history()
    if current in {intent.departed, intent.backup.admission}:
        return current
    transition = intent.transition()
    if (
        current.transition_event_id is not None
        and current.transition_sequence is not None
        and current
        == transition.admission(current.transition_event_id, current.transition_sequence)
    ):
        return current
    raise CoreStorageUnavailable("Native history is outside the exact restore intent.")


@contextmanager
def _with_history(selected, history):
    replacement = replace(
        selected, history_binding=CoreHistoryBinding(selected.history_binding.descriptor, history)
    )
    with replacement:
        yield replacement


def _publish_restore(lease, anchor, intent, retention):
    admission = lease.publish_history(intent.transition(), retention)
    observe_restore_publication(anchor, intent, admission)
    return admission


def _finish(selected, anchor, intent, admission, backup, retention):
    selected.restoration_storage().verify_publication(admission, retention)
    restore_objects(
        selected.home,
        Path(intent.backup_directory),
        backup.objects,
        excluded_resources=tuple(item.deletion.conversation_id for item in retention.exclusions),
    )
    # External exclusion remains held throughout this handoff. Even a prior
    # native handle cannot admit another supported operation between publications.
    binding = anchor.publish_admission(
        admission, restore_id=intent.restore_id, intent_digest=intent.digest
    )
    with selected.with_history(binding) as current:
        current.restoration_storage().finish_restoration(intent.transition(), admission)
    return settle_restore_record(anchor, intent, admission)


def apply_managed_restore(
    *,
    home: Path,
    configuration_file: Path,
    restore_id: str,
    review_digest: str,
    native_tool_directory: Path | None = None,
    vault=None,
):
    with _captain(home, configuration_file, vault) as (selected, custody):
        if selected.history_binding is None:
            raise CoreStorageUnavailable("Restore admission is not enrolled.")
        with exclusive_history(
            selected.home, custody=custody, binding=selected.history_binding
        ) as anchor:
            record = read_restore_record(anchor, restore_id)
            if record is None or record.phase != "prepared":
                raise CoreStorageUnavailable(
                    "Replacement was already entered; reconcile without replay."
                )
            intent = record.intent
            require_closed_restore_record(anchor, intent)
            if review_digest != intent.review_ack_digest:
                raise CoreStorageUnavailable(
                    "Acknowledge the complete exact restore review digest."
                )
            backup, _, retention = _artifacts(anchor, intent)
            if (
                backup.revision != selected.binding.admitted_revision
                or _candidate(selected, intent) != intent.departed
            ):
                raise CoreStorageUnavailable("Restore target changed before replacement entry.")
            with _with_history(selected, intent.departed) as recovery:
                namespace = recovery.restoration_storage()
                stamp, phase = namespace.inspect()
                departed = NamespaceStamp(
                    intent.departed.identity.store_id,
                    intent.departed.history_id,
                    intent.departed_generation,
                )
                if stamp != departed or phase not in {"draining", "migrating", "recovery"}:
                    raise CoreStorageUnavailable(
                        "Restore generation changed before replacement entry."
                    )
                with namespace.restoration(
                    expected_history=intent.departed,
                    departed=departed,
                    recovery=phase != "draining",
                ) as lease:
                    with lease.prepare_replacement(
                        native_tool_directory=native_tool_directory,
                        archive_path=Path(intent.backup_directory) / "core.dump",
                        archive_digest=backup.archive_digest,
                        fingerprint=backup.fingerprint,
                        tool_version=backup.tool_version,
                    ) as prepared:
                        enter_restore_replacement(anchor, intent)
                        prepared.replace()
                    admission = _publish_restore(lease, anchor, intent, retention)
            return _finish(selected, anchor, intent, admission, backup, retention)


def reconcile_managed_restore(*, home: Path, configuration_file: Path, restore_id: str, vault=None):
    """Observe exact prior replacement/publication; this function has no utility dispatch."""
    with _captain(home, configuration_file, vault) as (selected, custody):
        if selected.history_binding is None:
            raise CoreStorageUnavailable("Restore admission is not enrolled.")
        with exclusive_history(
            selected.home, custody=custody, binding=selected.history_binding
        ) as anchor:
            record = read_restore_record(anchor, restore_id)
            if record is None or record.phase == "prepared":
                raise CoreStorageUnavailable(
                    "Replacement has not entered; review and explicitly apply it."
                )
            intent = record.intent
            backup, _, retention = _artifacts(anchor, intent)
            if backup.revision != selected.binding.admitted_revision:
                raise CoreStorageUnavailable("Restore provider artifact changed.")
            current = _candidate(selected, intent)
            if current == intent.backup.admission and record.phase == "entered":
                require_closed_restore_record(anchor, intent)
                with _with_history(selected, current) as recovery:
                    namespace = recovery.restoration_storage()
                    departed = NamespaceStamp(
                        intent.departed.identity.store_id,
                        intent.departed.history_id,
                        intent.departed_generation,
                    )
                    with namespace.restoration(
                        expected_history=current, departed=departed, recovery=True
                    ) as lease:
                        lease.confirm_replacement(backup.fingerprint)
                        current = _publish_restore(lease, anchor, intent, retention)
            elif current.transition_digest == intent.transition().digest:
                selected.restoration_storage().verify_publication(current, retention)
                state = anchor.inspect()
                if state.phase == "ready":
                    # Files preceded external admission. Only the native generation
                    # and the final journal acknowledgement may still be pending.
                    if (
                        record.admission != current
                        or state.admission != current
                        or selected.history_binding.admission != current
                        or (state.restore_id, state.intent_digest)
                        != (intent.restore_id, intent.digest)
                    ):
                        raise CoreStorageUnavailable(
                            "Restore publication differs from its fixed receipt."
                        )
                    selected.restoration_storage().finish_restoration(intent.transition(), current)
                    return settle_restore_record(anchor, intent, current)
                observe_restore_publication(anchor, intent, current)
            else:
                raise CoreStorageUnavailable(
                    "Replacement is not positively verified; recovery stays closed without replay."
                )
            return _finish(selected, anchor, intent, current, backup, retention)
