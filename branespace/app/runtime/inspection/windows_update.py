"""Read-only reconciliation of private Windows state after native file completion.

The protected completion receipt supplies file authority. Private records only
reconstruct the exact account inventory; they cannot authorize file replacement,
repeat database admission, or establish runtime custody from private records.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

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
from branespace.app.runtime.storage.selection import select_core_storage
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


def _retained(anchor):
    journal = registration._read(anchor)
    if journal is None:
        raise DesktopServiceError("update_incomplete")
    update_id = journal["update_id"]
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
        or state["phase"]
        not in {
            "selected",
            "publishing",
            "published",
            "completing",
            "repairing",
            "completed",
        }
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
            or select_core_storage(home).binding != binding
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
