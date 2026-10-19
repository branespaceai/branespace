"""Exact continuation of an interrupted direct macOS application update.

This phase currently completes previously stopped consumers. It recognizes the
two exact sides of the atomic exchange and never reverses a completed exchange.
Native running-holder recovery remains a separate missing phase: these private
records cannot reconstruct lost OS descriptors or authorize a replacement PID.
"""

from __future__ import annotations

import hashlib
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_json,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)

from . import direct_update as update
from .application_guard import ApplicationUpdateIntent, NativeApplicationGuard
from .registration_update import (
    RegistrationUpdatePlan,
    _read,
    complete_stopped_registration_update,
    publish_registration_update,
    reconcile_registration_origin,
)
from .storage import admit_selected_core_update, inspect_selected_core_update


@dataclass(frozen=True, slots=True)
class _Repair:
    inspection: update._Inspection
    attempt: Path
    exchanged: bool
    digest: str

    def observation(self):
        return {
            "state": "update_repair_ready",
            "expected_update": self.digest,
            "instances": len(self.inspection.plans),
            "running_instances": 0,
        }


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


def _plans(spec, snapshot, entries, intent):
    if type(entries) is not list or not 1 <= len(entries) == len(snapshot.consumers) <= 64:
        raise DesktopServiceError("invalid_update_registration")
    plans, scopes, current = [], [], []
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
        # Do not turn an originally running consumer into a stopped completion
        # just because its updater disappeared. Native continuation is required.
        if evidence.get("was_running") is not False:
            raise DesktopServiceError("update_running_repair_required")
        if update._running(consumer.paths):
            raise DesktopServiceError("update_postponed")
        selected = consumer.selection
        before = replace(
            selected,
            spec=replace(
                selected.spec, expected_compatibility_record_sha256=entry["before_release"]
            ),
        )
        after = update._replacement(before, spec, intent.application)
        with personal_storage_runtime(consumer.paths.home, require_existing=True):
            binding = capture_settled_binding(consumer.paths.home)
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
            plan = RegistrationUpdatePlan(intent.update_id, before, after, prior, admitted, False)
            if plan.evidence() != evidence or binding not in (prior, admitted):
                raise DesktopServiceError("update_registration_changed")
            scope = None
            if binding == admitted:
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
                    "journal": _read(consumer.paths),
                }
            )
        plans.append(plan)
        scopes.append(scope)
    plans = tuple(plans)
    reconcile_registration_origin(snapshot, plans, expected_sha256=intent.registrations_sha256)
    return plans, tuple(scopes), current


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
    if native is None:
        completed = read_json(
            target.parent / f".{target.name}.branespace-update-completed-{identifier}"
        )
        if completed != raw or not exchanged:
            raise DesktopServiceError("application_guard_unconfirmed")
    plans, scopes, current = _plans(spec, snapshot, value["registrations"], intent)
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
    return _Repair(inspected, attempt, exchanged, digest)


def finish_pending(snapshot, pending):
    inspected, phase = pending.inspection, "repairing"
    try:
        with ExitStack() as stack:
            storage, runtimes, runners = {}, {}, {}
            for consumer in snapshot.consumers:
                home = consumer.paths.home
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
            for plan, scope in zip(inspected.plans, inspected.scopes, strict=True):
                expected = plan.storage_before if scope is not None else plan.storage_after
                if capture_settled_binding(plan.before.spec.app_home) != expected:
                    raise DesktopServiceError("storage_selection_changed")
            with NativeApplicationGuard(
                pending.attempt / "BranespacePackageGuard", inspected.intent, mode="resume"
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
                for plan, scope in zip(inspected.plans, inspected.scopes, strict=True):
                    if scope is not None:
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
                    runners[consumer.paths.home].close()
                    complete_stopped_registration_update(
                        snapshot,
                        plan,
                        custody=storage[consumer.paths.home],
                        runtime_custody=runtimes[consumer.paths.home],
                        application_guard=guard,
                    )
                snapshot.require_current()
                update._phase(pending.attempt, "completed")
        return {
            "state": "updated",
            "update_id": inspected.intent.update_id,
            "instances": len(inspected.plans),
            "restarted_instances": 0,
        }
    except BaseException as error:
        raise update.DirectUpdateIncomplete(inspected.intent.update_id, phase) from error
