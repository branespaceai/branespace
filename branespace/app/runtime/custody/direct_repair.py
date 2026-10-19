"""Exact continuation of an interrupted direct macOS application update.

Recognize the two exact sides of the atomic exchange without reversing it.
Running consumers require their existing native holder's recovered descriptors;
private records never reconstruct those handles or authorize a replacement PID.
"""

from __future__ import annotations

import hashlib
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_json,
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
from .receiver import (
    receive_native_update_custody,
    recover_native_update_custody,
)
from .registration_update import (
    RegistrationUpdatePlan,
    _read,
    complete_stopped_registration_update,
    publish_registration_update,
    reconcile_registration_origin,
)
from .storage import (
    admit_selected_core_update,
    finish_selected_core_update_publication,
    inspect_selected_core_update,
    inspect_selected_core_update_under_maintenance,
)
from .updates import InstanceUpdateObservation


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


def _plans(spec, snapshot, entries, intent, *, completed_application, exchanged):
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
        completed_running = (
            was_running and journal is not None and journal == {**evidence, "phase": "completed"}
        )
        if completed_running:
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
        before = replace(
            selected,
            spec=replace(
                selected.spec, expected_compatibility_record_sha256=entry["before_release"]
            ),
        )
        after = update._replacement(before, spec, intent.application)
        # Read only the closed boot binding while the native holder retains EX.
        # Database scope is reinspected after a new exact recovery grant in Apply.
        with (
            nullcontext()
            if native is not None
            else personal_storage_runtime(consumer.paths.home, require_existing=True)
        ):
            binding, publication = _storage_state(consumer.paths.home)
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
            plan = RegistrationUpdatePlan(
                intent.update_id, before, after, prior, admitted, was_running
            )
            if plan.evidence() != evidence or binding not in (prior, admitted):
                raise DesktopServiceError("update_registration_changed")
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
                if scope.storage.database_backup_required:
                    raise DesktopServiceError("update_storage_recovery_required")
                if scope.intent.migration_digest != entry["migration_digest"]:
                    raise DesktopServiceError("storage_selection_changed")
            current.append(
                {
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
    reconcile_registration_origin(snapshot, plans, expected_sha256=intent.registrations_sha256)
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
        (worker / "Contents/MacOS/BranespaceCLI").open("rb") as candidate,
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
                    if (
                        scope.storage.database_backup_required
                        or scope.intent.migration_digest != pending.migrations[index]
                    ):
                        raise DesktopServiceError("update_storage_recovery_required")
                    scopes[index] = scope
            with NativeApplicationGuard(
                pending.attempt / "BranespacePackageGuard",
                inspected.intent,
                mode=pending.guard_mode,
            ) as guard:
                if not pending.exchanged:
                    if guard.state == "completed":
                        raise DesktopServiceError("application_guard_unconfirmed")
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
                        finish_selected_core_update_publication(
                            plan.after.spec.app_home,
                            custody=storage[plan.after.spec.app_home],
                            expected=publication,
                        )
                    elif scope is not None:
                        admit_selected_core_update(
                            plan.after.spec.app_home,
                            custody=storage[plan.after.spec.app_home],
                            expected=scope,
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
