"""Read-only reconciliation of pending or completed native Windows updates.

Protected pending/completion records bind the native request. Private records only
reconstruct the exact account inventory; they cannot authorize file replacement,
repeat database admission, or establish runtime custody from private records.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID

from branespace.app.runtime.custody import registration_update as registration
from branespace.app.runtime.custody.application_guard import windows_package_request
from branespace.app.runtime.custody.registrations import (
    RegistrationSnapshot,
    SharedPackageRegistration,
    registered_consumers,
)
from branespace.app.runtime.desktop import application, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    read_bytes,
    read_json,
)
from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_maintenance_state,
)
from branespace.bootstrap.storage.runtime import personal_storage_runtime


@dataclass(frozen=True, slots=True)
class WindowsPackageRecovery:
    snapshot: RegistrationSnapshot
    plans: tuple[registration.RegistrationUpdatePlan, ...]
    attempt: Path
    request: bytes
    digest: str
    unfinished: tuple[bool, ...]
    require_completed: Callable[[], None]


def _retained(anchor, *, pending_id=None):
    if pending_id is None:
        journal = registration._read(anchor)
        if journal is None:
            raise DesktopServiceError("update_incomplete")
        update_id = journal["update_id"]
    else:
        try:
            if type(pending_id) is not str or str(UUID(pending_id)) != pending_id:
                raise ValueError
        except ValueError:
            raise DesktopServiceError("invalid_application_update") from None
        update_id = pending_id
    phases = (
        {
            "prepared",
            "stopping",
            "stopped",
            "backing_up",
            "backed_up",
            "admitting_storage",
            "storage_admitted",
            "registering",
            "selected",
            "repairing",
        }
        if pending_id is not None
        else {"selected", "publishing", "published", "completing", "repairing", "completed"}
    )
    attempt = anchor.directory.parent.parent / "package-updates" / update_id
    directory(attempt.parent, private=True)
    directory(attempt, private=True)
    value, state = read_json(attempt / "intent.json"), read_json(attempt / "state.json")
    if (
        set(value)
        != {
            "schema",
            "update_id",
            "selection_sha256",
            "private_registrations_sha256",
            "registrations",
            "storage_intents",
        }
        or value["schema"] != "branespace.windows_package_preparation.v2"
        or value["update_id"] != update_id
        or any(
            type(value[key]) is not str or re.fullmatch(r"[0-9a-f]{64}", value[key]) is None
            for key in ("selection_sha256", "private_registrations_sha256")
        )
        or set(state) != {"schema", "phase"}
        or state["schema"] != "branespace.package_owner_update_state.v1"
        or type(state["phase"]) is not str
        or state["phase"] not in phases
        or type(value["registrations"]) is not list
        or type(value["storage_intents"]) is not list
        or not 1 <= len(value["registrations"]) == len(value["storage_intents"]) <= 64
    ):
        raise DesktopServiceError("invalid_application_update")
    request = read_bytes(attempt / "request")
    try:
        original, installed, _records, compatibility, digest = windows_package_request(
            request, update_id
        )
    except ValueError, UnicodeError:
        raise DesktopServiceError("invalid_application_update") from None
    if (original.user_home, original.local_state_home, original.platform) != (
        anchor.user_home,
        anchor.local_state_home,
        anchor.platform,
    ) or digest != value["selection_sha256"]:
        raise DesktopServiceError("update_selection_changed")
    return attempt, value, state, request, installed, compatibility, original


def _plan(consumer, entry, storage_intent, spec, update_id):
    journal = registration._read(consumer.paths)
    if journal is None or journal["phase"] not in {"selected", "completed"}:
        raise DesktopServiceError("update_registration_changed")
    if journal["was_running"] and journal["phase"] != "completed":
        # Inspection never stops a holder. Apply must separately acquire every
        # native lock and bind the persisted origin before it may resume.
        windows.WindowsUserTask(consumer.paths).require_retirement_ready(consumer.selection)
    home = consumer.paths.home
    with personal_storage_runtime(home, require_existing=True):
        binding, maintenance = capture_maintenance_state(home)
        plan = registration.RegistrationUpdatePlan.from_recovery(
            entry,
            selected=consumer.selection,
            replacement=replace(consumer.selection, spec=replace(spec, app_home=home)),
            binding=binding,
            update_id=update_id,
        )
        intent = (
            None
            if storage_intent is None
            else CoreStorageMaintenance.from_bytes(json_bytes(storage_intent))
        )
        if (
            binding != plan.storage_after
            or selected_core_binding(home) != binding
            or (maintenance is not None and maintenance.after != binding)
            or (
                (plan.storage_before != binding or entry["migration_digest"] is not None)
                if intent is None
                else (
                    maintenance != intent
                    or intent.before != plan.storage_before
                    or intent.after != binding
                    or intent.migration_digest != entry["migration_digest"]
                )
            )
        ):
            raise DesktopServiceError("update_storage_recovery_required")
    if consumer.selection != plan.after or journal != {
        **plan.evidence(),
        "phase": journal["phase"],
    }:
        raise DesktopServiceError("update_registration_changed")
    return plan, journal


@contextmanager
def completed_package_recovery(anchor, spec):
    """Hold the original inventory and native receipt; make no durable changes."""
    if sys.platform != "win32" or anchor.platform != "win32":
        raise DesktopServiceError("desktop_user_required")
    windows.user_sid()
    retained = _retained(anchor)
    attempt, value, state, request, installed, compatibility, original = retained
    # The CLI may name any affected home. Native completion binds the original
    # first account record, so retain that anchor while proving caller membership.
    with registered_consumers(original, spec.compatibility_record_path.parent.parent) as snapshot:
        if _retained(anchor) != retained or not any(
            consumer.paths == anchor for consumer in snapshot.consumers
        ):
            raise DesktopServiceError("update_registration_changed")
        if (
            application.app_spec(installed, anchor.home) != spec
            or spec.expected_compatibility_record_sha256 != "sha256:" + compatibility
            or snapshot._application != installed
            or len(snapshot.consumers) != len(value["registrations"])
        ):
            raise DesktopServiceError("replacement_changed")
        pairs = tuple(
            _plan(consumer, entry, intent, spec, value["update_id"])
            for consumer, entry, intent in zip(
                snapshot.consumers, value["registrations"], value["storage_intents"], strict=True
            )
        )
        plans, journals = tuple(pair[0] for pair in pairs), tuple(pair[1] for pair in pairs)
        registration.reconcile_registration_origin(
            snapshot, plans, expected_sha256=value["private_registrations_sha256"]
        )
        with registration._windows_registration_completion(snapshot, plans[0], request) as proof:
            verify_web_shell_release(
                **{key: getattr(spec, key) for key in application.RELEASE_FILES},
                expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            )
            public = []
            for consumer, plan, journal in zip(snapshot.consumers, plans, journals, strict=True):
                before = SharedPackageRegistration.for_selection(consumer.paths, plan.before)
                after = SharedPackageRegistration.for_selection(consumer.paths, plan.after)
                if before is None or after is None:
                    raise DesktopServiceError("invalid_update_registration")
                observed = before._request("observe", consumer.paths.label)
                if observed not in {
                    (1, before._record("active")),
                    (1, after._record("active")),
                } or (journal["phase"] == "completed" and observed != (1, after._record("active"))):
                    raise DesktopServiceError("registration_changed")
                public.append(hashlib.sha256(observed[1]).hexdigest())
            digest = hashlib.sha256(
                json_bytes(
                    {
                        "intent": value,
                        "state": state,
                        "journals": journals,
                        "public": public,
                    }
                )
            ).hexdigest()
            snapshot.require_current()
            proof()
            yield WindowsPackageRecovery(
                snapshot,
                plans,
                attempt,
                request,
                digest,
                tuple(journal["phase"] != "completed" for journal in journals),
                proof,
            )
            proof()


@dataclass(frozen=True, slots=True)
class WindowsPendingRecovery:
    """Read-only private facts; file recovery still needs fresh owner custody."""

    snapshot: RegistrationSnapshot
    plans: tuple[registration.RegistrationUpdatePlan, ...]
    attempt: Path
    request: bytes
    scopes: tuple
    bindings: tuple
    publications: tuple
    backups: tuple
    installed: Path
    selection_digest: str
    retained: tuple
    prepublication: bool

    @property
    def unfinished(self):
        return tuple(True for _ in self.plans)


def _pending_plan(consumer, entry, storage_intent, spec, installed, update_id, attempt):
    from branespace.app.runtime.custody.direct_update import _replacement
    from branespace.app.runtime.custody.personal_backup import inspect_update_backup
    from branespace.app.runtime.custody.storage import inspect_selected_core_update
    from branespace.app.runtime.desktop.management import require_participant

    home = consumer.paths.home
    require_participant(consumer.paths, consumer.selection, retiring=True)
    with personal_storage_runtime(home, require_existing=True):
        binding, publication = capture_maintenance_state(home)
        plan = registration.RegistrationUpdatePlan.from_recovery(
            entry,
            selected=consumer.selection,
            replacement=_replacement(
                consumer.selection,
                spec,
                installed,
            ),
            binding=binding,
            update_id=update_id,
        )
        intent = (
            None
            if storage_intent is None
            else CoreStorageMaintenance.from_bytes(json_bytes(storage_intent))
        )
        if (
            (
                intent is None
                and (
                    plan.storage_before != plan.storage_after
                    or entry["migration_digest"] is not None
                )
            )
            or (
                intent is not None
                and intent
                != CoreStorageMaintenance(
                    plan.storage_before, plan.storage_after, entry["migration_digest"]
                )
            )
            or (publication is not None and publication != intent)
        ):
            raise DesktopServiceError("update_storage_recovery_required")
        scope = None
        if publication is None and binding == plan.storage_before and intent is not None:
            scope = inspect_selected_core_update(
                home, before=plan.storage_before, after=plan.storage_after
            )
            scope.storage.require_compatible_forward()
            if scope.intent != intent:
                raise DesktopServiceError("storage_selection_changed")
        elif publication is None and (
            binding != plan.storage_after or selected_core_binding(home) != binding
        ):
            raise DesktopServiceError("storage_selection_changed")
        backup = inspect_update_backup(attempt, plan, scope=scope, publication=intent)
    if consumer.selection == plan.after and binding != plan.storage_after:
        raise DesktopServiceError("update_registration_changed")
    journal = registration._read(consumer.paths)
    if (
        journal is not None
        and journal["update_id"] == update_id
        and (
            journal["phase"] == "completed"
            or (journal["phase"] == "selected" and binding != plan.storage_after)
        )
    ):
        raise DesktopServiceError("update_registration_changed")
    return plan, scope, binding, publication, backup


@contextmanager
def _pending_package_snapshot(request, update_id, candidate_spec):
    """Hold the exact private inventory for the native repair participant.

    The pending record is checked during inspection. It is not held through
    file completion, whose receipt necessarily replaces that record. Every
    mutating phase separately requires fresh native/runtime/storage custody.
    """
    from branespace.app.runtime.custody.application import (
        ApplicationCustodyError,
        windows_update_prepublication,
        windows_update_recovery_reservation,
    )
    from branespace.app.runtime.custody.registrations import _registration_facts

    if sys.platform != "win32":
        raise DesktopServiceError("desktop_user_required")
    owner = windows.user_sid()
    original, installed, records, compatibility, digest = windows_package_request(
        request, update_id
    )
    retained = _retained(original, pending_id=update_id)
    attempt, value, _state, saved_request, target, saved_compatibility, anchor = retained
    if (
        saved_request != request
        or anchor != original
        or target != installed
        or saved_compatibility != compatibility
        or candidate_spec.expected_compatibility_record_sha256 != "sha256:" + compatibility
    ):
        raise DesktopServiceError("update_selection_changed")
    verify_web_shell_release(
        **{key: getattr(candidate_spec, key) for key in application.RELEASE_FILES},
        expected_compatibility_record_sha256=candidate_spec.expected_compatibility_record_sha256,
    )
    with registered_consumers(original, installed, pending_update=(update_id, digest)) as snapshot:
        with windows_update_recovery_reservation(installed, update_id, digest) as proof:
            if _retained(original, pending_id=update_id) != retained:
                raise DesktopServiceError("update_selection_changed")
            if len(snapshot.consumers) != len(value["registrations"]):
                raise DesktopServiceError("registration_changed")
            observed = tuple(
                _pending_plan(
                    consumer, entry, intent, candidate_spec, installed, update_id, attempt
                )
                for consumer, entry, intent in zip(
                    snapshot.consumers,
                    value["registrations"],
                    value["storage_intents"],
                    strict=True,
                )
            )
            prepublication = _state["phase"] in {
                "prepared",
                "stopping",
                "stopped",
                "backing_up",
            } or any(
                item[4]["backup_required"] and item[4]["manifest_digest"] is None
                for item in observed
            )
            if prepublication:
                # Fresh capture is admissible only before every native move,
                # with every private selection and storage binding still old.
                try:
                    with windows_update_prepublication(installed, update_id, digest) as checkpoint:
                        for consumer, (plan, _scope, binding, publication, _backup) in zip(
                            snapshot.consumers, observed, strict=True
                        ):
                            if (
                                consumer.selection != plan.before
                                or binding != plan.storage_before
                                or publication is not None
                                or registration._read(consumer.paths) is not None
                            ):
                                raise DesktopServiceError("update_storage_recovery_required")
                        checkpoint()
                except ApplicationCustodyError as error:
                    raise DesktopServiceError("update_storage_recovery_required") from error
            plans = tuple(item[0] for item in observed)
            registration.reconcile_registration_origin(
                snapshot, plans, expected_sha256=value["private_registrations_sha256"]
            )
            if records != tuple(
                (
                    "\n".join(
                        (*_registration_facts(consumer.paths, plan.before, owner), "active", "")
                    )
                ).encode("ascii")
                for consumer, plan in zip(snapshot.consumers, plans, strict=True)
            ):
                raise DesktopServiceError("registration_changed")
            proof()
            snapshot.require_current()
        yield WindowsPendingRecovery(
            snapshot,
            plans,
            attempt,
            request,
            *(tuple(item[index] for item in observed) for index in range(1, 5)),
            installed,
            digest,
            retained,
            prepublication,
        )
        snapshot.require_current()


@contextmanager
def pending_package_recovery(request, update_id, candidate_spec):
    """Read-only inspection; retain and recheck the pending proof throughout."""
    from branespace.app.runtime.custody.application import (
        windows_update_prepublication,
        windows_update_recovery_reservation,
    )

    with (
        _pending_package_snapshot(request, update_id, candidate_spec) as pending,
        windows_update_recovery_reservation(
            pending.installed, update_id, pending.selection_digest
        ) as proof,
        (
            windows_update_prepublication(pending.installed, update_id, pending.selection_digest)
            if pending.prepublication
            else nullcontext()
        ),
    ):
        yield pending
        if _retained(pending.snapshot._anchor, pending_id=update_id) != pending.retained:
            raise DesktopServiceError("update_selection_changed")
        pending.snapshot.require_current()
        proof()
