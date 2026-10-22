"""Exact continuation of interrupted direct and native-package updates.

Recognize the two exact sides of the atomic exchange without reversing it.
Running consumers require their existing native holder's recovered descriptors;
private records never reconstruct those handles or authorize a replacement PID.
Windows admits only the stopped private tail after native file completion.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_json,
    write_bytes,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_maintenance_state,
)
from branespace.bootstrap.storage.runtime import (
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
)

from . import direct_update as update
from .application_guard import ApplicationUpdateIntent, NativeApplicationGuard
from .handoff import InstanceUpdateObservation
from .personal_backup import inspect_update_backup, recover_update_backups
from .receiver import (
    receive_native_update_custody,
    recover_native_update_custody,
)
from .registration_update import (
    RegistrationUpdatePlan,
    _read,
    complete_stopped_registration_update,
    publish_package_registration_update,
    publish_registration_update,
    reconcile_registration_origin,
)
from .registrations import read_package_records, registered_consumers
from .storage import (
    admit_selected_core_update,
    inspect_selected_core_update,
    inspect_selected_core_update_under_maintenance,
    resume_selected_core_update,
)


@dataclass(frozen=True, slots=True)
class _Repair:
    inspection: update._Inspection
    attempt: Path
    exchanged: bool
    digest: str
    bindings: tuple
    native: tuple
    migrations: tuple
    guard_mode: str
    publications: tuple

    def observation(self):
        return {
            "state": "update_repair_ready",
            "expected_update": self.digest,
            "instances": len(self.inspection.plans),
            "running_instances": sum(item is not None for item in self.native),
        }


def _native_update(home):
    try:
        value = request_installed_runtime_control(
            home, WebShellUpdateRequest(str(uuid4()), "inspect_update"), timeout_seconds=0.5
        )
        if type(value) is WebShellUpdateResult and value.state == "stopped":
            return InstanceUpdateObservation(
                home, value.generation_id, value.update_id, value.selection_digest, value.state
            )
    except WebShellControlError:
        pass
    return None


def _pending_intent(target, snapshot):
    marker = target.parent / f".{target.name}.branespace-update-pending"
    try:
        native = read_json(marker)
    except FileNotFoundError:
        native = None
    identifiers = set()
    for consumer in snapshot.consumers:
        journal = _read(consumer.paths)
        if journal is not None and journal["phase"] != "completed":
            identifiers.add(journal["update_id"])
        held = _native_update(consumer.paths.home)
        if held is not None:
            identifiers.add(held.update_id)
    if native is not None:
        try:
            intent = ApplicationUpdateIntent(
                Path(native["application"]),
                native["owner"],
                native["update_id"],
                native["previous_sha256"],
                native["candidate_sha256"],
                native["registrations_sha256"],
            )
        except KeyError, TypeError, ValueError:
            raise DesktopServiceError("invalid_application_update") from None
        if native != intent.payload() or intent.application != target or intent.owner != "direct":
            raise DesktopServiceError("invalid_application_update")
        identifiers.add(intent.update_id)
    if len(identifiers) > 1:
        raise DesktopServiceError("update_registration_changed")
    return (next(iter(identifiers)), native) if identifiers else None


def _storage_state(home):
    binding, maintenance = capture_maintenance_state(home)
    return binding, (
        maintenance if maintenance is not None and maintenance.after != binding else None
    )


def _plans(
    spec,
    snapshot,
    entries,
    intent,
    *,
    completed_application,
    exchanged,
    private_registrations_sha256=None,
    backup_attempt=None,
):
    if type(entries) is not list or not 1 <= len(entries) == len(snapshot.consumers) <= 64:
        raise DesktopServiceError("invalid_update_registration")
    plans, scopes, current, bindings, observations, publications = [], [], [], [], [], []
    keys = {
        "evidence",
        "before_release",
        "before_artifact",
        "after_artifact",
        "before_revision",
        "migration_digest",
    }
    for consumer, entry in zip(snapshot.consumers, entries, strict=True):
        if type(entry) is not dict or set(entry) != keys or type(entry["evidence"]) is not dict:
            raise DesktopServiceError("invalid_update_registration")
        evidence = entry["evidence"]
        was_running = evidence.get("was_running")
        if type(was_running) is not bool:
            raise DesktopServiceError("invalid_update_registration")
        journal, native, native_state = _read(consumer.paths), None, None
        completed = journal is not None and journal == {**evidence, "phase": "completed"}
        if completed:
            if not completed_application:
                raise DesktopServiceError("application_guard_unconfirmed")
        elif was_running:
            native = _native_update(consumer.paths.home)
            if (
                native is None
                or native.update_id != intent.update_id
                or native.selection_digest != intent.selection_digest
            ):
                raise DesktopServiceError("update_running_repair_required")
            native_state = update._observe_native_custody(native)
            if native_state not in ("retained", "recoverable"):
                raise DesktopServiceError("update_running_repair_required")
        elif update._running(consumer.paths):
            raise DesktopServiceError("update_postponed")
        selected = consumer.selection
        after = update._replacement(selected, spec, intent.application)
        # Read only the closed boot binding while the native holder retains EX.
        # Database scope is reinspected after a new exact recovery grant in Apply.
        with (
            nullcontext()
            if native is not None
            else personal_storage_runtime(consumer.paths.home, require_existing=True)
        ):
            binding, publication = _storage_state(consumer.paths.home)
            plan = RegistrationUpdatePlan.from_recovery(
                entry,
                selected=selected,
                replacement=after,
                binding=binding,
                update_id=intent.update_id,
            )
            prior, admitted = plan.storage_before, plan.storage_after
            if publication is not None and (
                not exchanged
                or prior == admitted
                or publication != CoreStorageMaintenance(prior, admitted, entry["migration_digest"])
            ):
                raise DesktopServiceError("storage_selection_changed")
            if (
                journal is not None
                and journal["update_id"] == intent.update_id
                and journal["phase"] == "completed"
                and binding != admitted
            ):
                raise DesktopServiceError("storage_selection_changed")
            scope = None
            if native is not None or publication is not None:
                pass
            elif binding == admitted:
                if select_core_storage(consumer.paths.home).binding != admitted:
                    raise DesktopServiceError("storage_selection_changed")
            else:
                scope = inspect_selected_core_update(
                    consumer.paths.home, before=prior, after=admitted
                )
                scope.storage.require_compatible_forward()
                if scope.storage.database_backup_required and backup_attempt is None:
                    raise DesktopServiceError("update_storage_recovery_required")
                if scope.intent.migration_digest != entry["migration_digest"]:
                    raise DesktopServiceError("storage_selection_changed")
            backup = None
            if backup_attempt is not None:
                backup = inspect_update_backup(
                    backup_attempt,
                    plan,
                    scope=scope,
                    publication=None
                    if prior == admitted
                    else CoreStorageMaintenance(prior, admitted, entry["migration_digest"]),
                )
                if exchanged and backup["backup_required"] and backup["manifest_digest"] is None:
                    raise DesktopServiceError("update_storage_recovery_required")
            current.append(
                {
                    "backup": backup,
                    "selection": selected.payload(),
                    "storage": hashlib.sha256(binding.to_bytes()).hexdigest(),
                    "publication": None
                    if publication is None
                    else hashlib.sha256(publication.to_bytes()).hexdigest(),
                    "journal": _read(consumer.paths),
                    "native": None
                    if native is None
                    else {"generation_id": native.generation_id, "state": native_state},
                }
            )
        plans.append(plan)
        scopes.append(scope)
        bindings.append(binding)
        observations.append(native)
        publications.append(publication)
    plans = tuple(plans)
    reconcile_registration_origin(
        snapshot,
        plans,
        expected_sha256=intent.registrations_sha256
        if private_registrations_sha256 is None
        else private_registrations_sha256,
    )
    return plans, tuple(scopes), current, tuple(bindings), tuple(observations), tuple(publications)


def _exchange_state(intent, retained):
    observed = (bundles.fingerprint(intent.application), bundles.fingerprint(retained))
    if observed == (intent.previous_sha256, intent.candidate_sha256):
        return False
    if observed == (intent.candidate_sha256, intent.previous_sha256):
        return True
    raise DesktopServiceError("replacement_changed")


def inspect_pending(anchor, spec, snapshot):
    target = update._target(anchor)
    pending = _pending_intent(target, snapshot)
    if pending is None:
        return None
    identifier, native = pending
    worker = update._candidate(anchor, spec)
    attempt = target.parent / ".branespace-app-updates" / ("normal-" + identifier)
    directory(attempt.parent, private=True)
    directory(attempt, private=True)
    value = read_json(attempt / "intent.json")
    if (
        set(value) != {"schema", "application", "expected_update", "registrations"}
        or value["schema"] != "branespace.direct_application_update.v2"
    ):
        raise DesktopServiceError("invalid_application_update")
    raw = value["application"]
    try:
        intent = ApplicationUpdateIntent(
            Path(raw["application"]),
            raw["owner"],
            raw["update_id"],
            raw["previous_sha256"],
            raw["candidate_sha256"],
            raw["registrations_sha256"],
        )
    except KeyError, TypeError, ValueError:
        raise DesktopServiceError("invalid_application_update") from None
    if (
        raw != intent.payload()
        or intent.application != target
        or intent.owner != "direct"
        or intent.update_id != identifier
        or (native is not None and native != raw)
        or bundles.fingerprint(worker) != intent.candidate_sha256
    ):
        raise DesktopServiceError("replacement_changed")
    # Reuse only the exact staged helper. A valid private path is not provenance.
    guard = NativeApplicationGuard(attempt / "BranespacePackageGuard", intent, mode="resume")
    guard._validate_helper()
    with (
        guard.helper.open("rb") as helper,
        update._command(worker).open("rb") as candidate,
    ):
        if (
            hashlib.file_digest(helper, "sha256").digest()
            != hashlib.file_digest(candidate, "sha256").digest()
        ):
            raise DesktopServiceError("replacement_changed")
    exchanged = _exchange_state(intent, attempt / "Retained.app")
    completed_application, guard_mode = False, "resume"
    if native is None:
        try:
            completed = read_json(
                target.parent / f".{target.name}.branespace-update-completed-{identifier}"
            )
        except FileNotFoundError:
            completed = None
        if completed is not None and completed == raw and exchanged:
            completed_application = True
        elif completed is None and not exchanged:
            guard_mode = "begin"  # Holders stopped before the first app guard began.
        else:
            raise DesktopServiceError("application_guard_unconfirmed")
    plans, scopes, current, bindings, observations, publications = _plans(
        spec,
        snapshot,
        value["registrations"],
        intent,
        completed_application=completed_application,
        exchanged=exchanged,
        backup_attempt=attempt,
    )
    inspected = update._Inspection(intent, plans, scopes, worker)
    # The original reviewed digest includes the original migration scopes even
    # when a repair observes their already-admitted database revision.
    consumers = []
    for plan, entry in zip(plans, value["registrations"], strict=True):
        evidence = plan.evidence()
        evidence.pop("update_id")
        consumers.append(evidence | {"migration_digest": entry["migration_digest"]})
    application = intent.payload()
    application.pop("update_id")
    original = hashlib.sha256(
        json_bytes({"application": application, "consumers": consumers})
    ).hexdigest()
    if original != value["expected_update"]:
        raise DesktopServiceError("update_selection_changed")
    snapshot.require_current()
    digest = hashlib.sha256(
        json_bytes(
            {
                "intent": value,
                "current": current,
                "exchanged": exchanged,
                "native_pending": native is not None,
            }
        )
    ).hexdigest()
    return _Repair(
        inspected,
        attempt,
        exchanged,
        digest,
        bindings,
        observations,
        tuple(entry["migration_digest"] for entry in value["registrations"]),
        guard_mode,
        publications,
    )


def finish_pending(snapshot, pending):
    inspected, phase = pending.inspection, "repairing"
    try:
        with ExitStack() as stack:
            storage, runtimes, runners, received, observations = {}, {}, {}, {}, {}
            scopes = list(inspected.scopes)
            for consumer, plan, native in zip(
                snapshot.consumers, inspected.plans, pending.native, strict=True
            ):
                home = consumer.paths.home
                if plan.was_running:
                    if native is None:  # Already completed: inspect, never restart again.
                        stack.enter_context(personal_storage_runtime(home, require_existing=True))
                        continue
                    state = update._observe_native_custody(native)
                    acquire = {
                        "retained": receive_native_update_custody,
                        "recoverable": recover_native_update_custody,
                    }.get(state)
                    if acquire is None:
                        raise DesktopServiceError("update_running_repair_required")
                    received[home] = stack.enter_context(acquire(native))
                    directory_fd, _, storage_fd, _, _, _ = received[home].descriptors
                    storage[home] = stack.enter_context(
                        borrow_native_storage_maintenance(
                            home, directory=directory_fd, descriptor=storage_fd
                        )
                    )
                    observations[home] = native
                    continue
                runners[home] = stack.enter_context(ExitStack())
                runners[home].enter_context(locked(consumer.paths.directory / "runner.lock"))
                runtimes[home] = stack.enter_context(_acquire_installed_runtime_lock(home))
                storage[home] = stack.enter_context(
                    personal_storage_maintenance(home, require_existing=True)
                )
            snapshot.require_current()
            # No input may drift between review, exclusion and native resumption.
            if (
                _exchange_state(inspected.intent, pending.attempt / "Retained.app")
                != pending.exchanged
            ):
                raise DesktopServiceError("replacement_changed")
            for index, (plan, expected, publication) in enumerate(
                zip(inspected.plans, pending.bindings, pending.publications, strict=True)
            ):
                if _storage_state(plan.before.spec.app_home) != (expected, publication):
                    raise DesktopServiceError("storage_selection_changed")
                home = plan.before.spec.app_home
                if expected == plan.storage_after:
                    if select_core_storage(home).binding != expected:
                        raise DesktopServiceError("storage_selection_changed")
                elif publication is None and pending.native[index] is not None:
                    scope = inspect_selected_core_update_under_maintenance(
                        home,
                        before=plan.storage_before,
                        after=plan.storage_after,
                        custody=storage[home],
                    )
                    scope.storage.require_compatible_forward()
                    if scope.intent.migration_digest != pending.migrations[index]:
                        raise DesktopServiceError("update_storage_recovery_required")
                    inspect_update_backup(pending.attempt, plan, scope=scope)
                    scopes[index] = scope
            with NativeApplicationGuard(
                pending.attempt / "BranespacePackageGuard",
                inspected.intent,
                mode=pending.guard_mode,
            ) as guard:
                if not pending.exchanged:
                    if guard.state == "completed":
                        raise DesktopServiceError("application_guard_unconfirmed")
                    recover_update_backups(
                        pending.attempt, snapshot.consumers, inspected.plans, scopes, storage
                    )
                    phase = "replacing"
                    update._phase(pending.attempt, phase)
                    bundles.swap(inspected.intent.application, pending.attempt / "Retained.app")
                if guard.state != "completed":
                    guard.verify_candidate()
                phase = "admitting_storage"
                update._phase(pending.attempt, phase)
                for plan, scope, publication in zip(
                    inspected.plans, scopes, pending.publications, strict=True
                ):
                    if publication is not None:
                        resume_selected_core_update(
                            plan.after.spec.app_home,
                            custody=storage[plan.after.spec.app_home],
                            expected=publication,
                            **update.update_backup_arguments(
                                pending.attempt, plan, publication=publication
                            ),
                        )
                    elif scope is not None:
                        admit_selected_core_update(
                            plan.after.spec.app_home,
                            custody=storage[plan.after.spec.app_home],
                            expected=scope,
                            **update.update_backup_arguments(pending.attempt, plan, scope=scope),
                        )
                phase = "registering"
                update._phase(pending.attempt, phase)
                for consumer, plan in zip(snapshot.consumers, inspected.plans, strict=True):
                    journal = _read(consumer.paths)
                    if (
                        journal is None
                        or journal["update_id"] != plan.update_id
                        or journal["phase"] != "completed"
                    ):
                        publish_registration_update(
                            snapshot, plan, custody=storage[plan.after.spec.app_home]
                        )
                if guard.state != "completed":
                    guard.complete()
                phase = "completing"
                update._phase(pending.attempt, phase)
                for consumer, plan in zip(snapshot.consumers, inspected.plans, strict=True):
                    if plan.was_running:
                        continue
                    runners[consumer.paths.home].close()
                    complete_stopped_registration_update(
                        snapshot,
                        plan,
                        custody=storage[consumer.paths.home],
                        runtime_custody=runtimes[consumer.paths.home],
                        application_guard=guard,
                    )
                phase = "restarting"
                update._phase(pending.attempt, phase)
                update._restart(received, observations, inspected.intent)
                snapshot.require_current()
                update._phase(pending.attempt, "completed")
        return {
            "state": "updated",
            "update_id": inspected.intent.update_id,
            "instances": len(inspected.plans),
            "restarted_instances": len(received),
        }
    except BaseException as error:
        raise update.DirectUpdateIncomplete(inspected.intent.update_id, phase) from error


@contextmanager
def _package_recovery(anchor, spec, *, native_intent=None, package_records=None):
    """Reconstruct an exact private plan for one of two native receipt boundaries.

    Without a native parent, only completion's private tail is admissible. A
    verified root parent may instead retain the pending file hold while this
    ordinary account reconciles its original storage and selection publication.
    """
    if (
        sys.platform not in {"darwin", "linux"}
        or anchor.platform != sys.platform
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("desktop_user_required")
    journal = _read(anchor)
    completed = native_intent is None
    if completed and journal is None:
        raise DesktopServiceError("update_incomplete")
    update_id = journal["update_id"] if completed else native_intent.update_id
    attempt = anchor.directory.parent.parent / "package-updates" / update_id
    directory(attempt.parent, private=True)
    directory(attempt, private=True)
    value, state = read_json(attempt / "intent.json"), read_json(attempt / "state.json")
    if (
        set(value) != {"schema", "application", "private_registrations_sha256", "registrations"}
        or value["schema"] != "branespace.package_owner_update.v1"
        or set(state) != {"schema", "phase"}
        or state["schema"] != "branespace.package_owner_update_state.v1"
        or state["phase"]
        not in (
            {"selected", "completing", "restarting", "repairing", "completed"}
            if completed
            else {
                "stopping",
                "stopped",
                "backing_up",
                "backed_up",
                "admitting_storage",
                "registering",
                "selected",
            }
        )
        or not isinstance(value["private_registrations_sha256"], str)
        or re.fullmatch(r"[0-9a-f]{64}", value["private_registrations_sha256"]) is None
    ):
        raise DesktopServiceError("invalid_application_update")
    raw = value["application"]
    try:
        intent = ApplicationUpdateIntent(
            Path(raw["application"]),
            raw["owner"],
            raw["update_id"],
            raw["previous_sha256"],
            raw["candidate_sha256"],
            raw["registrations_sha256"],
        )
    except KeyError, TypeError, ValueError:
        raise DesktopServiceError("invalid_application_update") from None
    resources = spec.compatibility_record_path.parent.parent
    target = resources if anchor.platform == "linux" else resources.parent.parent
    installed = bundles.shared_fingerprint(intent.application)
    exchanged = installed == intent.candidate_sha256 and (
        intent.previous_sha256 != intent.candidate_sha256
        or state["phase"] not in {"stopping", "stopped", "backing_up"}
    )
    if (
        raw != intent.payload()
        or not intent.package_owned
        or intent.update_id != update_id
        or (target != intent.application if completed else native_intent != intent)
        or target.lstat().st_uid != 0
        or update.application.app_spec(resources, anchor.home) != spec
        or bundles.shared_fingerprint(target) != intent.candidate_sha256
        or (not exchanged and (completed or installed != intent.previous_sha256))
    ):
        raise DesktopServiceError("replacement_changed")
    update.verify_web_shell_release(
        **{key: getattr(spec, key) for key in update.application.RELEASE_FILES},
        expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
    )
    guard = NativeApplicationGuard(attempt / "BranespacePackageGuard", intent, mode="resume")
    guard._validate_helper()
    with guard.helper.open("rb") as helper, update._command(target).open("rb") as installed:
        if (
            hashlib.file_digest(helper, "sha256").digest()
            != hashlib.file_digest(installed, "sha256").digest()
        ):
            raise DesktopServiceError("replacement_changed")
    records = read_package_records(attempt / "public-inventory")
    if not completed and package_records != records:
        raise DesktopServiceError("update_registration_changed")
    with registered_consumers(anchor, intent.application) as snapshot, ExitStack() as stack:
        if completed:
            stack.enter_context(guard)
            guard.require_completed()
        plans, scopes, current, bindings, native, publications = _plans(
            spec,
            snapshot,
            value["registrations"],
            intent,
            completed_application=completed,
            exchanged=exchanged,
            private_registrations_sha256=value["private_registrations_sha256"],
            backup_attempt=attempt,
        )
        snapshot.require_package_intent(intent, records)
        # Package completion follows every successful private storage/selection
        # publication. Any other state requires the installation owner's repair.
        if completed and any(
            binding != plan.storage_after
            or scope is not None
            or publication is not None
            or _read(consumer.paths)
            not in (
                {**plan.evidence(), "phase": "selected"},
                {**plan.evidence(), "phase": "completed"},
            )
            for consumer, plan, scope, binding, publication in zip(
                snapshot.consumers, plans, scopes, bindings, publications, strict=True
            )
        ):
            raise DesktopServiceError("update_storage_recovery_required")
        digest = hashlib.sha256(json_bytes({"intent": value, "current": current})).hexdigest()
        pending = _Repair(
            update._Inspection(intent, plans, scopes, target),
            attempt,
            exchanged,
            digest,
            bindings,
            native,
            tuple(entry["migration_digest"] for entry in value["registrations"]),
            "resume",
            publications,
        )
        yield snapshot, pending, records, guard


def _package_phase(attempt, phase):
    value = {"schema": "branespace.package_owner_update_state.v1", "phase": phase}
    if read_json(attempt / "state.json") != value:
        write_bytes(attempt / "state.json", json_bytes(value), replace=True)


class _PackageOwnerRepair(update._PackageOwnerUpdate):
    """Rejoin the original stopped participant, never repeat prepare or stop."""

    def __init__(self, snapshot, pending, records):
        self.snapshot, self.inspected, self.records = snapshot, pending.inspection, records
        self.pending, self.attempt = pending, pending.attempt
        self.helper = self.attempt / "BranespacePackageGuard"
        self._owner = os.getpid(), threading.get_ident()
        self._active, self.state = True, "backed_up" if pending.exchanged else "stopped"
        self._custody = ExitStack()
        self._storage, self._runtimes, self._received, self._runner_gates = {}, {}, {}, {}
        self._observations, self._group = {}, None
        try:
            for consumer, plan, native in zip(
                snapshot.consumers, self.inspected.plans, pending.native, strict=True
            ):
                home = consumer.paths.home
                if plan.was_running:
                    state = update._observe_native_custody(native)
                    acquire = {
                        "retained": receive_native_update_custody,
                        "recoverable": recover_native_update_custody,
                    }.get(state)
                    if acquire is None:
                        raise DesktopServiceError("update_running_repair_required")
                    custody = self._custody.enter_context(acquire(native))
                    self._received[home], self._observations[home] = custody, native
                    directory_fd, _, storage_fd, _, _, _ = custody.descriptors
                    self._storage[home] = self._custody.enter_context(
                        borrow_native_storage_maintenance(
                            home, directory=directory_fd, descriptor=storage_fd
                        )
                    )
                else:
                    gate = self._custody.enter_context(ExitStack())
                    self._runner_gates[home] = gate
                    gate.enter_context(locked(consumer.paths.directory / "runner.lock"))
                    self._runtimes[home] = self._custody.enter_context(
                        _acquire_installed_runtime_lock(home)
                    )
                    self._storage[home] = self._custody.enter_context(
                        personal_storage_maintenance(home, require_existing=True)
                    )
            self._unchanged(replaced=pending.exchanged)
        except BaseException:
            self.close()
            raise

    def backup(self):
        self._require("stopped")
        self._unchanged()
        self._phase("backing_up")
        recover_update_backups(
            self.attempt,
            self.snapshot.consumers,
            self.inspected.plans,
            self.inspected.scopes,
            self._storage,
        )
        self._unchanged()
        self._phase("backed_up")
        return "backed_up"

    def publish(self):
        self._require("backed_up")
        self._unchanged(replaced=True)
        scopes = list(self.inspected.scopes)
        for index, (plan, expected, publication) in enumerate(
            zip(self.inspected.plans, self.pending.bindings, self.pending.publications, strict=True)
        ):
            home = plan.before.spec.app_home
            if _storage_state(home) != (expected, publication):
                raise DesktopServiceError("storage_selection_changed")
            if expected == plan.storage_after:
                if select_core_storage(home).binding != expected:
                    raise DesktopServiceError("storage_selection_changed")
            elif publication is None and self.pending.native[index] is not None:
                scope = inspect_selected_core_update_under_maintenance(
                    home,
                    before=plan.storage_before,
                    after=plan.storage_after,
                    custody=self._storage[home],
                )
                scope.storage.require_compatible_forward()
                if scope.intent.migration_digest != self.pending.migrations[index]:
                    raise DesktopServiceError("update_storage_recovery_required")
                scopes[index] = scope
        self._phase("admitting_storage")
        for plan, scope, publication in zip(
            self.inspected.plans, scopes, self.pending.publications, strict=True
        ):
            home = plan.after.spec.app_home
            if publication is not None:
                resume_selected_core_update(
                    home,
                    custody=self._storage[home],
                    expected=publication,
                    **update.update_backup_arguments(self.attempt, plan, publication=publication),
                )
            elif scope is not None:
                admit_selected_core_update(
                    home,
                    custody=self._storage[home],
                    expected=scope,
                    **update.update_backup_arguments(self.attempt, plan, scope=scope),
                )
        self._phase("registering")
        for plan in self.inspected.plans:
            publish_registration_update(
                self.snapshot, plan, custody=self._storage[plan.after.spec.app_home]
            )
        self._unchanged(replaced=True)
        self._phase("selected")
        return "selected"


@contextmanager
def package_owner_repair(anchor, candidate_spec, intent, records):
    """A closed, root-peer-verified entry while native installation custody remains.

    Root owns only the file hold and public inventory. This participant acquires
    actual same-user runtime/storage custody before reporting that it has rejoined.
    """
    with _package_recovery(
        anchor, candidate_spec, native_intent=intent, package_records=records
    ) as (snapshot, pending, original, _guard):
        participant = _PackageOwnerRepair(snapshot, pending, original)
        try:
            yield participant
        finally:
            participant.close()


def repair_completed_package_update(anchor, spec, *, expected_update=None, apply=False):
    """Explicit same-user reconciliation after native package completion.

    Inspection is read-only. Apply binds that observation, completes only the
    unfinished private publications, and resumes only retained running holders.
    Completed consumers are read back, never restarted a second time.
    """
    if anchor.platform == "win32":
        return _repair_completed_windows_package(
            anchor, spec, expected_update=expected_update, apply=apply
        )
    with _package_recovery(anchor, spec) as (snapshot, pending, records, guard):
        inspected = pending.inspection
        unfinished = tuple(
            _read(consumer.paths)["phase"] != "completed" for consumer in snapshot.consumers
        )
        observation = {
            "state": "package_update_repair_ready" if any(unfinished) else "updated",
            "expected_update": pending.digest,
            "update_id": inspected.intent.update_id,
            "instances": len(inspected.plans),
            "running_instances": sum(item is not None for item in pending.native),
        }
        if not apply:
            return observation
        if expected_update != pending.digest:
            raise DesktopServiceError("update_selection_changed")
        try:
            if not any(unfinished):
                _package_phase(pending.attempt, "completed")
                return {**observation, "restarted_instances": 0}
            with ExitStack() as stack:
                storage, runtimes, runners, received, observations = {}, {}, {}, {}, {}
                for consumer, plan, native, needed in zip(
                    snapshot.consumers, inspected.plans, pending.native, unfinished, strict=True
                ):
                    if not needed:
                        continue
                    home = consumer.paths.home
                    if plan.was_running:
                        state = update._observe_native_custody(native)
                        acquire = {
                            "retained": receive_native_update_custody,
                            "recoverable": recover_native_update_custody,
                        }.get(state)
                        if acquire is None:
                            raise DesktopServiceError("update_running_repair_required")
                        received[home] = stack.enter_context(acquire(native))
                        directory_fd, _, storage_fd, _, _, _ = received[home].descriptors
                        storage[home] = stack.enter_context(
                            borrow_native_storage_maintenance(
                                home,
                                directory=directory_fd,
                                descriptor=storage_fd,
                            )
                        )
                        observations[home] = native
                    else:
                        runners[home] = stack.enter_context(ExitStack())
                        runners[home].enter_context(
                            locked(consumer.paths.directory / "runner.lock")
                        )
                        runtimes[home] = stack.enter_context(_acquire_installed_runtime_lock(home))
                        storage[home] = stack.enter_context(
                            personal_storage_maintenance(home, require_existing=True)
                        )
                snapshot.require_current()
                guard.require_completed()
                _package_phase(pending.attempt, "repairing")
                for plan, needed in zip(inspected.plans, unfinished, strict=True):
                    if not needed:
                        continue
                    home = plan.after.spec.app_home
                    if _storage_state(home) != (plan.storage_after, None):
                        raise DesktopServiceError("storage_selection_changed")
                    publish_package_registration_update(
                        snapshot,
                        plan,
                        custody=storage[home],
                        application_guard=guard,
                        package_records=records,
                    )
                    if not plan.was_running:
                        runners[home].close()
                        complete_stopped_registration_update(
                            snapshot,
                            plan,
                            custody=storage[home],
                            runtime_custody=runtimes[home],
                            application_guard=guard,
                            package_records=records,
                        )
                update._restart(received, observations, inspected.intent)
                snapshot.require_current()
                guard.require_completed()
                if any(
                    _read(consumer.paths) != {**plan.evidence(), "phase": "completed"}
                    for consumer, plan in zip(snapshot.consumers, inspected.plans, strict=True)
                ):
                    raise DesktopServiceError("update_incomplete")
                _package_phase(pending.attempt, "completed")
            return {**observation, "state": "updated", "restarted_instances": len(received)}
        except BaseException as error:
            raise update.DirectUpdateIncomplete(inspected.intent.update_id, "repairing") from error


def _repair_completed_windows_package(anchor, spec, *, expected_update, apply):
    """Finish only the stopped private tail after verified Windows file completion."""
    from branespace.app.runtime.inspection.windows_update import completed_package_recovery

    from .registration_update import (
        complete_windows_stopped_registration_update,
        publish_windows_package_registration_update,
    )

    with completed_package_recovery(anchor, spec) as pending:
        snapshot, plans = pending.snapshot, pending.plans
        observation = {
            "state": "package_update_repair_ready" if any(pending.unfinished) else "updated",
            "expected_update": pending.digest,
            "update_id": plans[0].update_id,
            "instances": len(plans),
            "running_instances": sum(plan.was_running for plan in plans),
        }
        if not apply:
            return observation
        if expected_update != pending.digest:
            raise DesktopServiceError("update_selection_changed")
        try:
            with ExitStack() as stack:
                custody, runtimes = {}, {}
                for consumer, needed in zip(snapshot.consumers, pending.unfinished, strict=True):
                    if not needed:
                        continue
                    home = consumer.paths.home
                    stack.enter_context(locked(consumer.paths.directory / "runner.lock"))
                    runtimes[home] = stack.enter_context(_acquire_installed_runtime_lock(home))
                    custody[home] = stack.enter_context(
                        personal_storage_maintenance(home, require_existing=True)
                    )
                snapshot.require_current()
                pending.require_completed()
                if any(pending.unfinished):
                    _package_phase(pending.attempt, "repairing")
                for plan, needed in zip(plans, pending.unfinished, strict=True):
                    if not needed:
                        continue
                    home = plan.after.spec.app_home
                    if _storage_state(home) != (plan.storage_after, None):
                        raise DesktopServiceError("storage_selection_changed")
                    publish_windows_package_registration_update(
                        snapshot,
                        plan,
                        custody=custody[home],
                        request=pending.request,
                    )
                    complete_windows_stopped_registration_update(
                        snapshot,
                        plan,
                        custody=custody[home],
                        runtime_custody=runtimes[home],
                        request=pending.request,
                    )
                snapshot.require_current()
                pending.require_completed()
                if any(
                    _read(consumer.paths) != {**plan.evidence(), "phase": "completed"}
                    for consumer, plan in zip(snapshot.consumers, plans, strict=True)
                ):
                    raise DesktopServiceError("update_incomplete")
                _package_phase(pending.attempt, "completed")
            return {**observation, "state": "updated", "restarted_instances": 0}
        except BaseException as error:
            raise update.DirectUpdateIncomplete(plans[0].update_id, "repairing") from error
