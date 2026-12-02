"""Private, exact service selections retained across package removal.

Only a native-parent-authenticated worker may act on these records. Neither
their existence nor the package manager's temporary ticket authorizes effects.
The instance home, storage binding and any credential references stay private.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from uuid import UUID

from branespace.app.runtime.desktop import launchd
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    read_json,
    remove_file,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import (
    DesktopSelection,
    ServicePaths,
    parse,
    workspace_definition,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.maintenance import capture_settled_binding

SCHEMA = "branespace.homebrew_private_handoff.v1"
HOLD = "homebrew-handoff.json"
PHASES = {
    "captured": {"detaching", "cancelled"},
    "detaching": {"detached"},
    "detached": {"preparing", "cancelled"},
    "preparing": {"prepared", "restoring"},
    "prepared": {"admitting", "restoring"},
    "restoring": {"admitted"},
    "admitting": {"admitted"},
    "admitted": {"selected"},
    "selected": {"restarting"},
    "restarting": {"completed"},
    "completed": set(),
    "cancelled": set(),
}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def identifier(value):
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError as error:
        raise DesktopServiceError("invalid_homebrew_handoff") from error
    return value


def sha256(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise DesktopServiceError("invalid_homebrew_handoff")
    return value


def handoff_pending(paths: ServicePaths):
    try:
        read_json(paths.directory / HOLD)
    except FileNotFoundError:
        return False
    # Even a malformed record remains a fence. Only the owning native operation
    # may reconcile it; ordinary install/start cannot turn it into fresh setup.
    return True


def require_no_handoff(paths: ServicePaths):
    if handoff_pending(paths):
        raise DesktopServiceError("homebrew_repair_required")


@dataclass(frozen=True)
class SavedConsumer:
    paths: ServicePaths
    selection: DesktopSelection
    storage: CoreStorageBinding
    evidence: dict
    was_running: bool
    update_only: bool


def _update_only(paths, selected, definition_sha256, was_running):
    """Recover the enrollment mode from the same private definition verified at detach."""
    if definition_sha256 == digest(workspace_definition(paths, selected)):
        if was_running:
            raise DesktopServiceError("invalid_homebrew_handoff")
        return True
    if definition_sha256 != digest(launchd.definition(paths, selected)):
        raise DesktopServiceError("invalid_homebrew_handoff")
    return False


class Checkpoint:
    def __init__(self, anchor: ServicePaths, operation: str):
        if anchor.platform != "darwin":
            raise DesktopServiceError("macos_user_required")
        self.anchor = anchor
        self.operation = identifier(operation)
        self.root = anchor.directory.parent.parent / "homebrew-handoffs"
        self.path = self.root / self.operation

    def capture(self, snapshot, running, request_digest):
        snapshot.require_current()
        if not 1 <= len(snapshot.consumers) <= 64:
            raise DesktopServiceError("invalid_homebrew_handoff")
        directory(self.root, private=True, create=True)
        self.path.mkdir(mode=0o700)  # Existing/uncertain operations are never replayed.
        entries = []
        for consumer in snapshot.consumers:
            require_no_handoff(consumer.paths)
            consumer.selection.require_home()
            was_running = consumer.paths.home in running
            _update_only(
                consumer.paths, consumer.selection, consumer.definition_sha256, was_running
            )
            value = {
                "selection": consumer.selection.payload(),
                "storage": json.loads(capture_settled_binding(consumer.paths.home).to_bytes()),
                "evidence": consumer.evidence(),
                "was_running": was_running,
            }
            raw = json_bytes(value)
            label = consumer.paths.label
            write_bytes(self.path / (label + ".json"), raw)
            entries.append({"label": label, "sha256": digest(raw)})
        snapshot.require_current()
        write_bytes(
            self.path / "intent.json",
            json_bytes(
                {
                    "schema": SCHEMA,
                    "operation": self.operation,
                    "request_sha256": sha256(request_digest),
                    "consumers": entries,
                }
            ),
        )
        self._write_state({"phase": "captured", "candidate_sha256": None}, replace=False)

    def _write_state(self, state, *, replace=True):
        write_bytes(self.path / "state.json", json_bytes(state), replace=replace)

    def state(self):
        value = read_json(self.path / "state.json")
        if (
            set(value) != {"phase", "candidate_sha256"}
            or value["phase"] not in PHASES
            or (
                value["candidate_sha256"] is not None
                and sha256(value["candidate_sha256"]) != value["candidate_sha256"]
            )
        ):
            raise DesktopServiceError("invalid_homebrew_handoff")
        if value["phase"] in {
            "preparing",
            "restoring",
            "prepared",
            "admitting",
            "admitted",
            "selected",
            "restarting",
            "completed",
        }:
            sha256(value["candidate_sha256"])
        elif value["candidate_sha256"] is not None:
            raise DesktopServiceError("invalid_homebrew_handoff")
        return value

    def advance(self, before, after):
        state = self.state()
        if state["phase"] != before or after not in PHASES.get(before, set()):
            raise DesktopServiceError("homebrew_repair_required")
        self._write_state({**state, "phase": after})

    def bind(self, candidate_digest):
        state = self.state()
        if state != {"phase": "detached", "candidate_sha256": None}:
            raise DesktopServiceError("homebrew_repair_required")
        self._write_state({"phase": "preparing", "candidate_sha256": sha256(candidate_digest)})

    def consumers(self, *, request_digest=None):
        intent = read_json(self.path / "intent.json")
        if (
            set(intent) != {"schema", "operation", "request_sha256", "consumers"}
            or intent["schema"] != SCHEMA
            or intent["operation"] != self.operation
            or type(intent["consumers"]) is not list
            or not 1 <= len(intent["consumers"]) <= 64
        ):
            raise DesktopServiceError("invalid_homebrew_handoff")
        sha256(intent["request_sha256"])
        if request_digest is not None and intent["request_sha256"] != request_digest:
            raise DesktopServiceError("invalid_homebrew_handoff")
        result, labels = [], set()
        for entry in intent["consumers"]:
            if (
                type(entry) is not dict
                or set(entry) != {"label", "sha256"}
                or type(entry["label"]) is not str
                or re.fullmatch(r"ai\.branespace\.desktop\.[0-9a-f]{24}", entry["label"]) is None
                or entry["label"] in labels
            ):
                raise DesktopServiceError("invalid_homebrew_handoff")
            labels.add(entry["label"])
            value = read_json(self.path / (entry["label"] + ".json"))
            if (
                digest(json_bytes(value)) != sha256(entry["sha256"])
                or set(value) != {"selection", "storage", "evidence", "was_running"}
                or type(value["was_running"]) is not bool
            ):
                raise DesktopServiceError("invalid_homebrew_handoff")
            selected = parse(value["selection"])
            paths = ServicePaths(selected.spec.app_home, self.anchor.user_home, "darwin")
            selected.require_home()
            if paths.label != entry["label"]:
                raise DesktopServiceError("invalid_homebrew_handoff")
            binding = CoreStorageBinding.from_bytes(json_bytes(value["storage"]))
            evidence = value["evidence"]
            if (
                type(evidence) is not dict
                or set(evidence)
                != {"registration_id", "installation_id", "selection_sha256", "definition_sha256"}
                or evidence["registration_id"] != paths.label
                or evidence["installation_id"] != selected.installation_id
                or evidence["selection_sha256"] != digest(json_bytes(selected.payload()))
            ):
                raise DesktopServiceError("invalid_homebrew_handoff")
            update_only = _update_only(
                paths, selected, evidence["definition_sha256"], value["was_running"]
            )
            result.append(
                SavedConsumer(paths, selected, binding, evidence, value["was_running"], update_only)
            )
        return tuple(result)

    def fence(self):
        for consumer in self.consumers():
            path = consumer.paths.directory / HOLD
            expected = {
                "schema": SCHEMA,
                "operation": self.operation,
                "selection_sha256": consumer.evidence["selection_sha256"],
            }
            try:
                current = read_json(path)
            except FileNotFoundError:
                write_bytes(path, json_bytes(expected), replace=False)
            else:
                if current != expected:
                    raise DesktopServiceError("homebrew_repair_required")

    def require_fences(self):
        for consumer in self.consumers():
            if read_json(consumer.paths.directory / HOLD) != {
                "schema": SCHEMA,
                "operation": self.operation,
                "selection_sha256": consumer.evidence["selection_sha256"],
            }:
                raise DesktopServiceError("homebrew_repair_required")

    def release_fences(self):
        if self.state()["phase"] not in {"restarting", "completed", "cancelled"}:
            raise DesktopServiceError("homebrew_repair_required")
        for consumer in self.consumers():
            path = consumer.paths.directory / HOLD
            try:
                current = read_json(path)
            except FileNotFoundError:
                continue  # Exact completion may have lost its acknowledgement.
            if current != {
                "schema": SCHEMA,
                "operation": self.operation,
                "selection_sha256": consumer.evidence["selection_sha256"],
            }:
                raise DesktopServiceError("homebrew_repair_required")
            remove_file(path)
