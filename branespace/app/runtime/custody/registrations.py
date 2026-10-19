"""Private saved-registration inventory for a same-user macOS/Linux update.

This is not the shared package inventory: it neither discovers other OS users
nor proves foreground/runtime settlement. It supplies exact saved consumers to
the installation owner, retaining registration/operator exclusion while held.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.desktop import launchd, systemd
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_bytes,
    read_json,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.desktop.inputs import directory as application_directory
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, parse

_LABEL = re.compile(r"ai\.branespace\.desktop\.[0-9a-f]{24}")
_RELEASE_PATHS = (
    "compatibility_record_path",
    "compatibility_lock_path",
    "shell_archive_path",
    "core_wheel_path",
    "integration_contract_path",
)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _startup_definition(paths: ServicePaths, selection: DesktopSelection):
    if paths.platform == "linux":
        return paths.unit, systemd.definition(paths, selection)
    if paths.platform == "darwin":
        return paths.plist, launchd.definition(paths, selection)
    raise DesktopServiceError("registration_inventory_unavailable")


@dataclass(frozen=True, slots=True)
class RegisteredConsumer:
    paths: ServicePaths
    selection: DesktopSelection
    definition_sha256: str

    def evidence(self) -> dict[str, object]:
        # The shared/native inventory must never receive a home, command or
        # credential from this private selection. Only bounded coordinates.
        return {
            "registration_id": self.paths.label,
            "installation_id": self.selection.installation_id,
            "selection_sha256": _digest(json_bytes(self.selection.payload())),
            "definition_sha256": self.definition_sha256,
        }


def _names(root: Path) -> tuple[str, ...]:
    names = []
    with os.scandir(root) as entries:
        for entry in entries:
            if len(names) >= 1024:
                raise DesktopServiceError("registration_inventory_unavailable")
            names.append(entry.name)
    return tuple(sorted(names))


def _capture(anchor: ServicePaths, application: Path) -> tuple[RegisteredConsumer, ...]:
    root = anchor.directory.parent
    directory(root, private=True)
    application_directory(application)
    known, consumers = set(), []
    for name in _names(root):
        if name == ".coordination":
            continue
        if _LABEL.fullmatch(name) is None:
            raise DesktopServiceError("registration_inventory_unavailable")
        entry = root / name
        directory(entry, private=True)
        try:
            selected = parse(read_json(entry / "selection.json"))
        except FileNotFoundError:
            # An interrupted unpublished entry or retired operator directory
            # is harmless only if it has no saved startup definition below.
            continue
        paths = ServicePaths(selected.spec.app_home, anchor.user_home, anchor.platform)
        if paths.directory != entry:
            raise DesktopServiceError("registration_changed")
        known.add(name)
        references = (
            selected.interpreter,
            *(getattr(selected.spec, field) for field in _RELEASE_PATHS),
            *selected.spec.plugin_source_roots,
        )
        # Resolving a reference is classification only. Aliased inputs must not
        # hide a consumer; their ordinary release admission still rejects them.
        if not any(
            path.is_relative_to(application) or path.resolve().is_relative_to(application)
            for path in references
        ):
            continue
        if paths.home.is_relative_to(application):
            raise DesktopServiceError("registration_changed")
        selected.require_home()
        startup_file, expected = _startup_definition(paths, selected)
        try:
            raw = read_bytes(startup_file)
        except OSError as error:
            raise DesktopServiceError("registration_changed") from error
        if raw != expected:
            raise DesktopServiceError("registration_changed")
        consumers.append(RegisteredConsumer(paths, selected, _digest(raw)))
    # Saved orphan startup entries cannot disappear from an update merely because
    # their private selection was lost. Live manager state remains a separate
    # check by the installation owner before it prepares an update.
    startup_root = (anchor.unit if anchor.platform == "linux" else anchor.plist).parent
    suffix = ".service" if anchor.platform == "linux" else ".plist"
    directory(startup_root)
    for name in _names(startup_root):
        if (
            name.startswith("ai.branespace.desktop.")
            and name.endswith(suffix)
            and (
                _LABEL.fullmatch(name[: -len(suffix)]) is None or name[: -len(suffix)] not in known
            )
        ):
            raise DesktopServiceError("registration_changed")
    return tuple(consumers)


class RegistrationSnapshot:
    def __init__(self, anchor, application, consumers):
        self._anchor, self._application, self._consumers = anchor, application, consumers
        self._current_consumers = consumers
        self._owner = (os.getpid(), threading.current_thread())
        self._active = True
        self._digest = self._fingerprint(consumers)

    def _fingerprint(self, consumers):
        return _digest(
            json_bytes(
                {
                    "schema": "branespace.desktop_consumer_snapshot.v1",
                    "application": str(self._application),
                    "uid": os.getuid(),
                    "consumers": [consumer.evidence() for consumer in consumers],
                }
            )
        )

    @property
    def consumers(self) -> tuple[RegisteredConsumer, ...]:
        return self._consumers

    @property
    def sha256(self) -> str:
        return self._digest

    def require_current(self) -> None:
        if not self._active or (os.getpid(), threading.current_thread()) != self._owner:
            raise DesktopServiceError("registration_inventory_unavailable")
        if self._fingerprint(_capture(self._anchor, self._application)) != self._fingerprint(
            self._current_consumers
        ):
            raise DesktopServiceError("registration_changed")

    def _publish_selection(self, consumer, replacement):
        """Only the normal-update owner calls this after release/storage checks.

        Keep the inspected inventory digest immutable. Advance the live expected
        selections after each exact write so a multi-instance operation retains
        registration exclusion without accepting unrelated inventory drift.
        """
        self.require_current()
        if consumer not in self._current_consumers or (
            _digest(_startup_definition(consumer.paths, replacement)[1])
            != consumer.definition_sha256
        ):
            raise DesktopServiceError("registration_changed")
        expected = tuple(
            RegisteredConsumer(item.paths, replacement, item.definition_sha256)
            if item == consumer
            else item
            for item in self._current_consumers
        )
        try:
            write_bytes(consumer.paths.selection, json_bytes(replacement.payload()), replace=True)
        finally:
            # An fsync/acknowledgement failure can follow an atomic replacement.
            # Recognize only these exact bytes; never replay an uncertain write
            # or accept an unrelated consumer change as our own publication.
            if self._capture_matches(expected):
                self._current_consumers = expected

    def _capture_matches(self, consumers):
        return self._fingerprint(_capture(self._anchor, self._application)) == self._fingerprint(
            consumers
        )


@contextmanager
def registered_consumers(anchor: ServicePaths, application: Path):
    """Hold the current user's saved selections, including stopped instances.

    Call require_current immediately before the owning operation uses the digest.
    No package mutation, startup, storage admission or complete inventory claim
    follows from this snapshot alone. Windows and shared-package inventories are separate.
    """
    if (
        anchor.platform not in {"darwin", "linux"}
        or os.name != "posix"
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("registration_inventory_unavailable")
    if not application.is_absolute() or application.resolve(strict=True) != application:
        raise DesktopServiceError("invalid_app_bundle")
    with registration_locked(anchor.directory.parent), ExitStack() as custody:
        consumers = _capture(anchor, application)
        for consumer in consumers:
            custody.enter_context(locked(consumer.paths.directory / "operator.lock"))
        snapshot = RegistrationSnapshot(anchor, application, consumers)
        try:
            snapshot.require_current()
            yield snapshot
        finally:
            snapshot._active = False
