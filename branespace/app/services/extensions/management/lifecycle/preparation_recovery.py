"""Retain one exact native preparation across process loss.

This private checkpoint coordinates a stopped supervisor with the initiating
Shell. The selected database owns preparation receipts and activation outcomes.
"""

import hashlib
import re
from dataclasses import dataclass, replace

from branespace.app.runtime.desktop.files import (
    directory,
    json_bytes,
    locked,
    read_json,
    write_bytes,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .preparation_decision import preparation_decision_from_inputs
from .record_handoff import RecordPreparationIntent
from .record_preparation import inspect_record_schema_preparation

_SCHEMA = "branespace.native_record_preparation.v1"
_FILE = "plugin-record-preparation.json"
_FAILURE_REASONS = {"approval_changed", "storage_unavailable", "schema_unverified"}
_PHASES = {
    "preparing": {"activating", "stopped", "failed", "completed"},
    "activating": {"completed", "failed"},
    "stopped": {"preparing", "completed", "failed"},
    "failed": {"preparing", "completed"},
    "completed": set(),
}


@dataclass(frozen=True, slots=True)
class RetainedPreparation:
    intent: RecordPreparationIntent
    shell_origin: str
    phase: str
    revision: int
    runtime_ready: bool = False
    reason: str | None = None

    def __post_init__(self):
        port = (
            re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", self.shell_origin)
            if type(self.shell_origin) is str
            else None
        )
        if (
            type(self.intent) is not RecordPreparationIntent
            or not port
            or int(port[1]) > 65535
            or type(self.phase) is not str
            or self.phase not in _PHASES
            or type(self.runtime_ready) is not bool
            or (self.runtime_ready and self.phase not in {"stopped", "failed"})
            or (
                self.reason is not None
                and (
                    self.phase != "failed"
                    or type(self.reason) is not str
                    or self.reason not in _FAILURE_REASONS
                )
            )
            or type(self.revision) is not int
            or not 1 <= self.revision < 2**63
        ):
            raise RecordSchemaUnavailable("The saved plugin update cannot be verified.")

    def to_payload(self):
        return {
            "schema": _SCHEMA,
            "intent": self.intent.to_payload(),
            "shell_origin": self.shell_origin,
            "phase": self.phase,
            "revision": self.revision,
            "runtime_ready": self.runtime_ready,
            "reason": self.reason,
        }


def load_preparation(home):
    """Read the complete operation without creating state during normal startup."""
    try:
        data = read_json(home / "runs" / _FILE)
    except FileNotFoundError:
        return None
    required = {"schema", "intent", "shell_origin", "phase", "revision"}
    if (
        not required <= data.keys() <= required | {"runtime_ready", "reason"}
        or data["schema"] != _SCHEMA
    ):
        raise RecordSchemaUnavailable("The saved plugin update cannot be verified.")
    return RetainedPreparation(
        RecordPreparationIntent.from_payload(data["intent"]),
        data["shell_origin"],
        data["phase"],
        data["revision"],
        data.get("runtime_ready", False),
        data.get("reason"),
    )


def retain_preparation(home, intent, *, shell_origin):
    """Record a newly admitted handoff before the first preparation effect.

    Only a fresh settled runtime may present a new accepted handoff. A stopped
    or failed operation that could not safely restart has no running Core to
    admit a new command. Resumes use the retained request and its exact revision.
    """
    retained = RetainedPreparation(intent, shell_origin, "preparing", 1)
    location = home / "runs"
    directory(location, private=True)
    with locked(location / "plugin-record-preparation.lock"):
        previous = load_preparation(home)
        if previous is not None and (
            (previous.phase != "completed" and not previous.runtime_ready)
            or previous.intent.request_id == intent.request_id
        ):
            raise RecordSchemaUnavailable("Another plugin update still owns preparation.")
        write_bytes(location / _FILE, json_bytes(retained.to_payload()), replace=True)
    return retained


def update_preparation(home, retained, *, phase, runtime_ready=False, reason=None):
    """Publish a phase for this exact request and revision under file custody."""
    location = home / "runs"
    with locked(location / "plugin-record-preparation.lock"):
        current = load_preparation(home)
        if current != retained or current is None:
            raise RecordSchemaUnavailable("The saved plugin update changed before settlement.")
        if phase == current.phase:
            if reason is None:
                reason = current.reason
            if runtime_ready is current.runtime_ready and reason == current.reason:
                return current
            if current.runtime_ready:
                raise RecordSchemaUnavailable("The plugin preparation phase is unavailable.")
        elif runtime_ready or current.runtime_ready or phase not in _PHASES[current.phase]:
            raise RecordSchemaUnavailable("The plugin preparation phase is unavailable.")
        updated = replace(
            current,
            phase=phase,
            revision=current.revision + 1,
            runtime_ready=runtime_ready,
            reason=reason,
        )
        write_bytes(location / _FILE, json_bytes(updated.to_payload()), replace=True)
    return updated


def inspect_preparation_recovery(*, home, plugin_source_roots, intent, custody):
    """Inspect the approved instance, source, release, history, and activation under exclusion."""
    require_storage_maintenance(custody, home)
    with select_core_storage(home) as selected:
        intent.require_binding(selected)
        port = selected.record_schema_maintenance()
        if port is None:
            raise RecordSchemaUnavailable("This database cannot recover the saved plugin update.")
        inputs = port.inspect_preparation_inputs(
            intent.plugin_id, activation_failure_event_id=intent.activation_failure_event_id
        )
        disposition = preparation_decision_from_inputs(inputs, intent)
        if inputs.revision != selected.binding.admitted_revision:
            raise RecordSchemaApprovalChanged("The selected database revision has changed.")
        request = inspect_record_schema_preparation(
            home=home,
            plugin_id=intent.plugin_id,
            plugin_source_roots=plugin_source_roots,
            selected=selected,
            maintenance_inputs=inputs,
        )
        if not intent.matches_request(request):
            raise RecordSchemaApprovalChanged("The plugin selected for the update has changed.")
        return disposition


def preparation_runtime_ready(*, home, intent, custody):
    """A new normal runtime may be started only after ordinary storage admission succeeds."""
    require_storage_maintenance(custody, home)
    try:
        with select_core_storage(home) as selected:
            if (
                hashlib.sha256(selected.binding.to_bytes()).hexdigest()
                != intent.storage_binding_digest
            ):
                return False
            with (
                selected.conversation_storage().runtime_session(readonly=True) as session,
                session.read_snapshot(),
            ):
                history = session.require_observed_history(session.admitted_history)
                return history.history_id == intent.storage_history_id
    except CoreStorageUnavailable:
        return False
