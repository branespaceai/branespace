"""Exact private registration publication within an installation-owner update.

This phase does not replace files, admit a database, clear the application guard,
or restart a service. Its durable hold survives interrupted publication. Only the
owning update's verified completion/repair may retire it; ordinary login/start
must not interpret a selected registration as completion of the whole update.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from uuid import UUID

from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, parse
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    require_storage_maintenance,
)

from .registrations import _RELEASE_PATHS, RegistrationSnapshot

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
        # It neither retargets a registration nor changes setup/pairing semantics.
        if (
            self.before == self.after
            or self.after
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
    value = _read(paths)
    return value is not None and value["phase"] != "completed"


def require_no_registration_update(paths: ServicePaths) -> None:
    """Ordinary desktop operations cannot supersede an unfinished owning update."""
    if registration_update_pending(paths):
        raise DesktopServiceError("update_incomplete")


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
        or select_core_storage(home, vault=vault).binding != plan.storage_after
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
