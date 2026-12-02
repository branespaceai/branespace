"""Exact private registration publication within an installation-owner update.

This phase does not replace files, admit a database, clear the application guard,
or restart a service. Its durable hold survives interrupted publication. Only the
owning update's verified completion/repair may retire it; ordinary login/start
must not interpret a selected registration as completion of the whole update.
"""

from __future__ import annotations

import hashlib
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from uuid import UUID

from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    read_json,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, parse
from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    require_storage_maintenance,
)

from .registrations import _RELEASE_PATHS, RegistrationSnapshot, SharedPackageRegistration

_SCHEMA = "branespace.desktop_registration_update.v1"
_FILENAME = "registration-update.json"
_DIGESTS = {"before_sha256", "after_sha256", "storage_before_sha256", "storage_after_sha256"}


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except ValueError, AttributeError:
        return False


@dataclass(frozen=True, slots=True)
class RegistrationUpdatePlan:
    update_id: str
    before: DesktopSelection
    after: DesktopSelection
    storage_before: CoreStorageBinding
    storage_after: CoreStorageBinding
    was_running: bool

    def __post_init__(self):
        if (
            not _uuid(self.update_id)
            or type(self.was_running) is not bool
            or type(self.before) is not DesktopSelection
            or type(self.after) is not DesktopSelection
            or type(self.storage_before) is not CoreStorageBinding
            or type(self.storage_after) is not CoreStorageBinding
        ):
            raise DesktopServiceError("invalid_update_registration")
        # This bounded phase supports an in-place release at the existing paths.
        # Reinstall may retain the exact selection. It still needs the owning
        # update's settlement, storage custody, journal and completion proof.
        # It neither retargets a registration nor changes setup/pairing semantics.
        if (
            self.after
            != replace(
                self.before,
                spec=replace(
                    self.before.spec,
                    expected_compatibility_record_sha256=(
                        self.after.spec.expected_compatibility_record_sha256
                    ),
                ),
            )
            or parse(self.before.payload()) != self.before
            or parse(self.after.payload()) != self.after
        ):
            raise DesktopServiceError("registration_changed")
        if self.storage_after != self.storage_before and (
            self.storage_after.artifact_digest == self.storage_before.artifact_digest
            or self.storage_after
            != replace(
                self.storage_before,
                artifact_digest=self.storage_after.artifact_digest,
                selection_revision=self.storage_before.selection_revision + 1,
            )
        ):
            raise DesktopServiceError("storage_selection_changed")

    def evidence(self):
        # Private operational coordinates, not duplicated configuration or data.
        return {
            "schema": _SCHEMA,
            "update_id": self.update_id,
            "installation_id": self.before.installation_id,
            "before_sha256": _sha256(json_bytes(self.before.payload())),
            "after_sha256": _sha256(json_bytes(self.after.payload())),
            "storage_before_sha256": _sha256(self.storage_before.to_bytes()),
            "storage_after_sha256": _sha256(self.storage_after.to_bytes()),
            "was_running": self.was_running,
        }

    def recovery_record(self, *, migration_digest=None):
        """Retain the non-secret delta needed after the current selection changes.

        Paths, identity and database destination remain in their original owners.
        These coordinates reconstruct a plan, never file/storage/start authority.
        """
        if migration_digest is not None and (
            type(migration_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", migration_digest) is None
        ):
            raise DesktopServiceError("invalid_update_registration")
        return {
            "evidence": self.evidence(),
            "before_release": self.before.spec.expected_compatibility_record_sha256,
            "before_artifact": self.storage_before.artifact_digest,
            "after_artifact": self.storage_after.artifact_digest,
            "before_revision": self.storage_before.selection_revision,
            "migration_digest": migration_digest,
        }

    @classmethod
    def from_recovery(cls, entry, *, selected, replacement, binding, update_id):
        """Reconcile retained coordinates with either side of a live selection.

        The caller independently verifies the request, native receipt, inventory,
        release and custody. Reading a plan authorizes no replay or completion.
        """
        keys = {
            "evidence",
            "before_release",
            "before_artifact",
            "after_artifact",
            "before_revision",
            "migration_digest",
        }
        if (
            type(entry) is not dict
            or set(entry) != keys
            or type(entry["evidence"]) is not dict
            or type(entry["evidence"].get("was_running")) is not bool
            or type(selected) is not DesktopSelection
            or type(replacement) is not DesktopSelection
            or type(binding) is not CoreStorageBinding
            or type(entry["before_release"]) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", entry["before_release"]) is None
            or type(entry["before_revision"]) is not int
            or not 1 <= entry["before_revision"] < 2**63
            or any(
                type(entry[key]) is not str or re.fullmatch(r"[0-9a-f]{64}", entry[key]) is None
                for key in ("before_artifact", "after_artifact")
            )
            or (
                entry["migration_digest"] is not None
                and (
                    type(entry["migration_digest"]) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", entry["migration_digest"]) is None
                )
            )
        ):
            raise DesktopServiceError("invalid_update_registration")
        before = replace(
            selected,
            spec=replace(
                selected.spec, expected_compatibility_record_sha256=entry["before_release"]
            ),
        )
        prior = replace(
            binding,
            artifact_digest=entry["before_artifact"],
            selection_revision=entry["before_revision"],
        )
        admitted = replace(
            prior,
            artifact_digest=entry["after_artifact"],
            selection_revision=prior.selection_revision
            + (entry["before_artifact"] != entry["after_artifact"]),
        )
        plan = cls(
            update_id, before, replacement, prior, admitted, entry["evidence"]["was_running"]
        )
        if (
            plan.evidence() != entry["evidence"]
            or selected not in (plan.before, plan.after)
            or binding not in (plan.storage_before, plan.storage_after)
        ):
            raise DesktopServiceError("update_registration_changed")
        return plan


def _read(paths: ServicePaths):
    try:
        value = read_json(paths.directory / _FILENAME)
    except FileNotFoundError:
        return None
    if (
        set(value) != _DIGESTS | {"schema", "update_id", "installation_id", "was_running", "phase"}
        or value["schema"] != _SCHEMA
        or not _uuid(value["update_id"])
        or not _uuid(value["installation_id"])
        or type(value["was_running"]) is not bool
        or value["phase"] not in ("pending", "selected", "completed")
        or any(
            type(value[key]) is not str or re.fullmatch(r"[0-9a-f]{64}", value[key]) is None
            for key in _DIGESTS
        )
    ):
        raise DesktopServiceError("invalid_update_registration")
    return value


def registration_update_pending(paths: ServicePaths) -> bool:
    """Read-only startup fence, including a lost selection-write acknowledgement."""
    from .homebrew.checkpoint import handoff_pending

    if handoff_pending(paths):
        return True
    value = _read(paths)
    return value is not None and value["phase"] != "completed"


def require_no_registration_update(paths: ServicePaths) -> None:
    """Ordinary desktop operations cannot supersede an unfinished owning update."""
    from .homebrew.checkpoint import require_no_handoff

    require_no_handoff(paths)
    if registration_update_pending(paths):
        raise DesktopServiceError("update_incomplete")


def reconcile_registration_origin(snapshot, plans, *, expected_sha256):
    """Reconstruct an exact interrupted inventory while retaining its live locks.

    Each changed selection must have this update's matching private journal.
    Reconstructed prior coordinates must reproduce the original native intent's
    inventory digest. This establishes no application, database or restart
    authority; those checks remain with the owning repair operation.
    """
    if type(snapshot) is not RegistrationSnapshot or type(plans) is not tuple:
        raise DesktopServiceError("invalid_update_registration")
    snapshot.require_current()
    current = snapshot._current_consumers
    if not 1 <= len(current) == len(plans) <= 64:
        raise DesktopServiceError("registration_changed")
    prior = []
    for consumer, plan in zip(current, plans, strict=True):
        if (
            type(plan) is not RegistrationUpdatePlan
            or consumer.paths.home != plan.before.spec.app_home
            or consumer.selection not in (plan.before, plan.after)
        ):
            raise DesktopServiceError("registration_changed")
        journal = _read(consumer.paths)
        if journal is not None and journal["update_id"] == plan.update_id:
            if {key: journal[key] for key in plan.evidence()} != plan.evidence() or (
                journal["phase"] in ("selected", "completed") and consumer.selection != plan.after
            ):
                raise DesktopServiceError("update_registration_changed")
        elif consumer.selection != plan.before or (
            journal is not None
            and (
                journal["phase"] != "completed"
                or journal["after_sha256"] != _sha256(json_bytes(plan.before.payload()))
                or journal["installation_id"] != plan.before.installation_id
            )
        ):
            raise DesktopServiceError("update_registration_changed")
        prior.append(replace(consumer, selection=plan.before))
    prior = tuple(prior)
    if snapshot._fingerprint(prior) != expected_sha256:
        raise DesktopServiceError("registration_changed")
    snapshot._consumers, snapshot._digest = prior, expected_sha256
    snapshot.require_current()


def publish_registration_update(
    snapshot: RegistrationSnapshot,
    plan: RegistrationUpdatePlan,
    *,
    custody: StorageMaintenanceCustody,
    vault=None,
) -> str:
    """Publish after verified replacement and exact selected-storage admission.

    The same-user installation owner supplies the inspected prior running state
    and retains native application/runtime custody throughout. This operation
    requires the inventory's live registration/operator locks and the existing
    exclusive database gate. A repeat only reconciles this exact journal; it
    never restarts, re-admits storage or clears a failure/recovery state.
    """
    if type(snapshot) is not RegistrationSnapshot or type(plan) is not RegistrationUpdatePlan:
        raise DesktopServiceError("invalid_update_registration")
    snapshot.require_current()
    home = plan.before.spec.app_home
    consumer = next((item for item in snapshot._current_consumers if item.paths.home == home), None)
    if consumer is None or consumer.selection not in (plan.before, plan.after):
        raise DesktopServiceError("registration_changed")
    paths = consumer.paths
    current = _read(paths)
    replacing_completed = current is not None and current["phase"] == "completed"
    if replacing_completed:
        if (
            current["after_sha256"] != _sha256(json_bytes(plan.before.payload()))
            or current["installation_id"] != plan.before.installation_id
            or current["update_id"] == plan.update_id
        ):
            raise DesktopServiceError("update_registration_changed")
        current = None
    evidence = plan.evidence()
    if current is not None and {key: current[key] for key in evidence} != evidence:
        raise DesktopServiceError("update_registration_changed")
    if (current is None and consumer.selection != plan.before) or (
        current is not None and current["phase"] == "selected" and consumer.selection != plan.after
    ):
        raise DesktopServiceError("update_registration_changed")
    require_storage_maintenance(custody, home)
    plan.after.require_home()
    # The verified candidate worker runs outside replaceable application files.
    # Ordinary login's exact interpreter PATH check cannot apply here. The
    # release verifier still checks this worker's installed Core/runtime bytes;
    # the installation owner retains the native guard over the verified bundle.
    verify_web_shell_release(
        **{field: getattr(plan.after.spec, field) for field in _RELEASE_PATHS},
        expected_compatibility_record_sha256=plan.after.spec.expected_compatibility_record_sha256,
    )
    if (
        capture_settled_binding(home) != plan.storage_after
        or selected_core_binding(home, vault=vault) != plan.storage_after
    ):
        raise DesktopServiceError("storage_selection_changed")
    snapshot.require_current()
    require_storage_maintenance(custody, home)
    if capture_settled_binding(home) != plan.storage_after:
        raise DesktopServiceError("storage_selection_changed")
    if current is not None and current["phase"] == "selected":
        return "selected"
    if current is None:
        write_bytes(
            paths.directory / _FILENAME,
            json_bytes({**evidence, "phase": "pending"}),
            replace=replacing_completed,
        )
    if consumer.selection != plan.after:
        snapshot._publish_selection(consumer, plan.after)
    snapshot.require_current()
    require_storage_maintenance(custody, home)
    write_bytes(
        paths.directory / _FILENAME,
        json_bytes({**evidence, "phase": "selected"}),
        replace=True,
    )
    return "selected"


def publish_package_registration_update(
    snapshot: RegistrationSnapshot,
    plan: RegistrationUpdatePlan,
    *,
    custody: StorageMaintenanceCustody,
    application_guard,
    package_records: tuple[bytes, ...],
    vault=None,
) -> str:
    """Advance only this owner's public record after exact package completion.

    Private selection and storage have already been admitted under live custody.
    The installer must release its public inventory lease before this phase. The
    private selected journal remains a startup fence on every failure, including
    a committed native CAS whose reply was lost. This neither clears that journal
    nor starts a service; the stopped/running completion paths remain separate.
    """
    from .application_guard import NativeApplicationGuard

    if (
        type(snapshot) is not RegistrationSnapshot
        or type(plan) is not RegistrationUpdatePlan
        or type(application_guard) is not NativeApplicationGuard
        or application_guard.intent.update_id != plan.update_id
    ):
        raise DesktopServiceError("invalid_update_registration")
    snapshot.require_package_intent(application_guard.intent, package_records)
    return _publish_package_registration_update(
        snapshot, plan, custody, application_guard.require_completed, vault
    )


@contextmanager
def _windows_registration_completion(snapshot, plan, request):
    """Bind the account's original inventory to the exact native completion."""
    from .application import windows_update_completion
    from .application_guard import windows_package_request

    if type(snapshot) is not RegistrationSnapshot or type(plan) is not RegistrationUpdatePlan:
        raise DesktopServiceError("invalid_update_registration")
    anchor, application, records, compatibility, digest = windows_package_request(
        request, plan.update_id
    )
    snapshot.require_current()
    if (
        anchor.platform != "win32"
        or anchor != snapshot._anchor
        or application != snapshot._application
        or plan.after.spec.expected_compatibility_record_sha256 != "sha256:" + compatibility
    ):
        raise DesktopServiceError("registration_changed")
    expected = []
    for consumer in snapshot.consumers:
        shared = SharedPackageRegistration.for_selection(consumer.paths, consumer.selection)
        if shared is None or shared._command != application / "bin/Branespace.exe":
            raise DesktopServiceError("registration_changed")
        expected.append(shared._record("active"))
    if not expected or sorted(records) != sorted(expected):
        raise DesktopServiceError("registration_changed")
    with windows_update_completion(application, plan.update_id, digest) as require_completed:
        yield require_completed


def publish_windows_package_registration_update(snapshot, plan, *, custody, request):
    """Publish this account's exact records only after native file completion."""
    with _windows_registration_completion(snapshot, plan, request) as require_completed:
        return _publish_package_registration_update(snapshot, plan, custody, require_completed)


def complete_windows_stopped_registration_update(
    snapshot, plan, *, custody, runtime_custody, request
):
    """Finish a previously stopped Windows instance under its retained locks.

    Public publication is read back, never repeated. A running instance requires
    the separate listener-preserving restart path; this cannot mark it finished.
    """
    from branespace.app.runtime.desktop.management import require_participant
    from branespace.app.runtime.desktop.runner import read_state
    from branespace.app.runtime.web_shell.installed_endpoints import InstalledRuntimeCustody

    if (
        type(plan) is not RegistrationUpdatePlan
        or plan.was_running
        or type(runtime_custody) is not InstalledRuntimeCustody
    ):
        raise DesktopServiceError("invalid_update_registration")
    home, evidence = plan.after.spec.app_home, plan.evidence()
    with _windows_registration_completion(snapshot, plan, request) as require_completed:
        consumer = next(
            (item for item in snapshot._current_consumers if item.paths.home == home), None
        )
        original = next((item for item in snapshot.consumers if item.paths.home == home), None)
        if (
            consumer is None
            or original is None
            or consumer.selection != plan.after
            or original.selection != plan.before
            or consumer.paths.platform != "win32"
        ):
            raise DesktopServiceError("registration_changed")
        paths = consumer.paths
        runtime_custody.require_windows(home)
        require_storage_maintenance(custody, home)
        current, state = _read(paths), read_state(paths)
        if (
            current is None
            or current["phase"] not in ("selected", "completed")
            or {key: current[key] for key in evidence} != evidence
            or state["state"] not in ("stopped", "needs_attention")
            or capture_settled_binding(home) != plan.storage_after
            or selected_core_binding(home) != plan.storage_after
        ):
            raise DesktopServiceError("update_registration_changed")
        require_participant(paths, plan.after, retiring=True)
        shared = SharedPackageRegistration.for_selection(paths, plan.after)
        if shared is None:
            raise DesktopServiceError("invalid_update_registration")
        shared.require_active()
        require_completed()
        snapshot.require_current()
        runtime_custody.require_windows(home)
        require_storage_maintenance(custody, home)
        if (
            _read(paths) != current
            or read_state(paths) != state
            or capture_settled_binding(home) != plan.storage_after
        ):
            raise DesktopServiceError("update_registration_changed")
        completed = {**evidence, "phase": "completed"}
        if current != completed:
            write_bytes(paths.directory / _FILENAME, json_bytes(completed), replace=True)
        if _read(paths) != completed:
            raise DesktopServiceError("update_registration_changed")
        require_completed()
        return "completed"


def _publish_package_registration_update(snapshot, plan, custody, require_completed, vault=None):
    home = plan.after.spec.app_home
    consumer = next((item for item in snapshot._current_consumers if item.paths.home == home), None)
    original = next((item for item in snapshot.consumers if item.paths.home == home), None)
    if (
        consumer is None
        or original is None
        or consumer.selection != plan.after
        or original.selection != plan.before
    ):
        raise DesktopServiceError("registration_changed")
    paths, evidence = consumer.paths, plan.evidence()
    require_storage_maintenance(custody, home)
    current = _read(paths)
    if (
        current is None
        or current["phase"] not in ("selected", "completed")
        or {key: current[key] for key in evidence} != evidence
        or capture_settled_binding(home) != plan.storage_after
        or selected_core_binding(home, vault=vault) != plan.storage_after
    ):
        raise DesktopServiceError("update_registration_changed")
    before = SharedPackageRegistration.for_selection(paths, plan.before)
    after = SharedPackageRegistration.for_selection(paths, plan.after)
    if before is None or after is None:
        raise DesktopServiceError("invalid_update_registration")
    require_completed()
    before.publish_replacement(after)
    require_completed()
    snapshot.require_current()
    require_storage_maintenance(custody, home)
    if _read(paths) != current or capture_settled_binding(home) != plan.storage_after:
        raise DesktopServiceError("update_registration_changed")
    return "active"


def complete_stopped_registration_update(
    snapshot: RegistrationSnapshot,
    plan: RegistrationUpdatePlan,
    *,
    custody: StorageMaintenanceCustody,
    runtime_custody,
    application_guard,
    package_records: tuple[bytes, ...] | None = None,
    vault=None,
) -> str:
    """Complete an originally stopped consumer without starting or clearing it.

    The owning updater has published every selection and completed the native
    application guard. Its live private inventory and exclusive runtime/database
    custody exclude starts through this final journal transition. A completed
    journal is readback only; no storage admission or restart is repeated.
    """
    from branespace.app.runtime.desktop import launchd, systemd
    from branespace.app.runtime.desktop.runner import read_state
    from branespace.app.runtime.web_shell.installed_endpoints import (
        InstalledRuntimeCustody,
        _borrow_native_installed_runtime_lock,
    )

    from .application_guard import NativeApplicationGuard

    if (
        type(snapshot) is not RegistrationSnapshot
        or type(plan) is not RegistrationUpdatePlan
        or plan.was_running
        or type(runtime_custody) is not InstalledRuntimeCustody
        or type(application_guard) is not NativeApplicationGuard
        or application_guard.intent.update_id != plan.update_id
    ):
        raise DesktopServiceError("invalid_update_registration")
    package = application_guard.intent.package_owned
    if (package and package_records is None) or (
        not package
        and (
            package_records is not None
            or application_guard.intent.registrations_sha256 != snapshot.sha256
        )
    ):
        raise DesktopServiceError("invalid_update_registration")
    snapshot.require_current()
    home = plan.after.spec.app_home
    consumer = next((item for item in snapshot._current_consumers if item.paths.home == home), None)
    if consumer is None or consumer.selection != plan.after:
        raise DesktopServiceError("registration_changed")
    paths, evidence = consumer.paths, plan.evidence()
    platform = systemd if paths.platform == "linux" else launchd
    relative = "bin/branespace" if paths.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    if platform._native_launcher(plan.after) != application_guard.intent.application / relative:
        raise DesktopServiceError("invalid_update_registration")
    descriptor = runtime_custody.duplicate_native_handle()
    try:
        with (
            _borrow_native_installed_runtime_lock(home, descriptor),
            locked(paths.directory / "runner.lock"),
        ):
            require_storage_maintenance(custody, home)
            current = _read(paths)
            if (
                current is None
                or current["phase"] not in ("selected", "completed")
                or {key: current[key] for key in evidence} != evidence
                or read_state(paths)["state"] not in ("stopped", "needs_attention")
                or capture_settled_binding(home) != plan.storage_after
                or selected_core_binding(home, vault=vault) != plan.storage_after
            ):
                raise DesktopServiceError("update_registration_changed")
            application_guard.require_completed()
            if package:
                publish_package_registration_update(
                    snapshot,
                    plan,
                    custody=custody,
                    application_guard=application_guard,
                    package_records=package_records,
                    vault=vault,
                )
            snapshot.require_current()
            require_storage_maintenance(custody, home)
            if _read(paths) != current or capture_settled_binding(home) != plan.storage_after:
                raise DesktopServiceError("update_registration_changed")
            completed = {**evidence, "phase": "completed"}
            if current != completed:
                write_bytes(paths.directory / _FILENAME, json_bytes(completed), replace=True)
            if _read(paths) != completed:
                raise DesktopServiceError("update_registration_changed")
            return "completed"
    finally:
        os.close(descriptor)
