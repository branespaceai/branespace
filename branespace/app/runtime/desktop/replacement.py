"""Explicit same-user app replacement before the separate installed update review."""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

from branespace.app.runtime.custody.registration_update import require_no_registration_update
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

from . import application, bundles, management, runner
from .files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_json,
    registration_locked,
    write_bytes,
)
from .launchd import LaunchAgent
from .selection import DesktopSelection, ServicePaths, load, parse, update_only

SCHEMA = "branespace.desktop_app_replacement.v1"


def destination(paths: ServicePaths) -> Path:
    return paths.user_home / "Applications/Branespace.app"


def workspace(paths: ServicePaths) -> Path:
    return destination(paths).parent / ".branespace-app-updates"


def _digest(value: dict[str, object]) -> str:
    return hashlib.sha256(json_bytes(value)).hexdigest()


def _resources(spec: WebShellLaunchSpec) -> Path:
    return spec.compatibility_record_path.parent.parent


def _require_registration(paths: ServicePaths, *, digest: str) -> DesktopSelection:
    try:
        selected = load(paths)
    except FileNotFoundError as error:
        raise DesktopServiceError("service_registration_required") from error
    if update_only(paths, selected):
        raise DesktopServiceError("service_registration_required")
    selected.require_home()
    resources = destination(paths) / "Contents/Resources"
    if (
        selected.spec.app_home != paths.home
        or paths.home.is_relative_to(destination(paths))
        or selected.interpreter != resources / "runtime/bin/python3.14"
        or selected.spec.expected_compatibility_record_sha256 != digest
        or selected.spec.plugin_source_roots != (resources / "plugins",)
        or any(
            getattr(selected.spec, key) != resources / "release" / name
            for key, name in application.RELEASE_FILES.items()
        )
        or selected.spec.storage_setup
        or selected.spec.rebind_origin
    ):
        raise DesktopServiceError("registration_changed")
    LaunchAgent(paths).require_definition(selected)
    entries = list(paths.directory.parent.iterdir())
    if len(entries) > 1024:
        raise DesktopServiceError("replacement_shared_app")
    for entry in entries:
        if entry == paths.directory:
            continue
        directory(entry, private=True)
        try:
            other = parse(read_json(entry / "selection.json"))
        except FileNotFoundError:
            continue
        references = (
            other.interpreter,
            *(getattr(other.spec, key) for key in application.RELEASE_FILES),
            *other.spec.plugin_source_roots,
        )
        if any(path.is_relative_to(destination(paths)) for path in references):
            raise DesktopServiceError("replacement_shared_app")
    return selected


def _manifest_digest(app: Path) -> str:
    value = read_json(app / "Contents/Resources/desktop.json")
    if (
        set(value) != {"schema", "compatibility_sha256"}
        or value["schema"] != application.APP_SCHEMA
        or type(value["compatibility_sha256"]) is not str
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", value["compatibility_sha256"])
    ):
        raise DesktopServiceError("invalid_app_bundle")
    return value["compatibility_sha256"]


def _pending(paths: ServicePaths) -> dict[str, object] | None:
    try:
        value = read_json(workspace(paths) / "pending.json")
    except FileNotFoundError:
        return None
    if (
        set(value) != {"schema", "home", "previous", "candidate", "selection", "release", "staging"}
        or value["schema"] != SCHEMA
        or value["home"] != str(paths.home)
        or any(
            type(value[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}", value[key])
            for key in ("previous", "candidate", "selection")
        )
        or type(value["release"]) is not str
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", value["release"])
        or type(value["staging"]) is not str
        or not re.fullmatch(r"attempt-[a-zA-Z0-9_-]+", value["staging"])
    ):
        raise DesktopServiceError("replacement_changed")
    return value


def _positions(paths: ServicePaths, pending: dict[str, object]) -> str:
    installed = bundles.fingerprint(destination(paths))
    staged = bundles.fingerprint(workspace(paths) / pending["staging"] / "Retained.app")
    if (installed, staged) == (pending["previous"], pending["candidate"]):
        return "ready"
    if (installed, staged) == (pending["candidate"], pending["previous"]):
        return "replaced"
    raise DesktopServiceError("replacement_changed")


def inspect(paths: ServicePaths, spec: WebShellLaunchSpec) -> dict[str, object]:
    """Read-only confirmation binds the local candidate, installed files and home."""
    require_no_registration_update(paths)
    source = _resources(spec).parent.parent
    target = destination(paths)
    if source == target or source.is_relative_to(target) or target.is_relative_to(source):
        raise DesktopServiceError("invalid_app_bundle")
    directory(target.parent)
    candidate = bundles.fingerprint(source)
    if bundles.identity(source) != bundles.identity(target):
        raise DesktopServiceError("invalid_app_bundle")
    pending = _pending(paths)
    if pending is not None:
        if (
            candidate != pending["candidate"]
            or spec.expected_compatibility_record_sha256 != pending["release"]
        ):
            raise DesktopServiceError("replacement_changed")
        position = _positions(paths, pending)
        return {"state": "replacement_" + position, "expected_update": _digest(pending)}
    current = _manifest_digest(target)
    previous = bundles.fingerprint(target)
    if previous == candidate:
        return {"state": "already_installed"}
    selected = _require_registration(paths, digest=current)
    if runner.read_state(paths)["reason"] == runner.UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("update_review_required")
    bundles.verify(source, user_home=paths.user_home)
    bundles.verify(target, user_home=paths.user_home)
    return {
        "state": "replacement_ready",
        "expected_update": _digest(
            {
                "home": str(paths.home),
                "previous": previous,
                "candidate": candidate,
                "selection": _digest(selected.payload()),
                "release": spec.expected_compatibility_record_sha256,
            }
        ),
    }


def apply(
    paths: ServicePaths, spec: WebShellLaunchSpec, *, expected_update: str | None
) -> dict[str, object]:
    require_no_registration_update(paths)
    if type(expected_update) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_update):
        raise DesktopServiceError("replacement_changed")
    root = workspace(paths)
    directory(root, private=True, create=True)
    with (
        locked(root / "operator.lock"),
        registration_locked(paths.directory.parent),
        locked(paths.directory / "operator.lock"),
    ):
        shown = inspect(paths, spec)
        if shown.get("expected_update") != expected_update:
            raise DesktopServiceError("replacement_changed")
        pending = _pending(paths)
        if pending is None:
            source = _resources(spec).parent.parent
            selected = _require_registration(paths, digest=_manifest_digest(destination(paths)))
            attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=root))
            staged = attempt / "Retained.app"
            bundles.copy(source, staged, user_home=paths.user_home)
            bundles.verify(staged, user_home=paths.user_home)
            pending = {
                "schema": SCHEMA,
                "home": str(paths.home),
                "previous": bundles.fingerprint(destination(paths)),
                "candidate": bundles.fingerprint(staged, flush=True),
                "selection": _digest(selected.payload()),
                "release": spec.expected_compatibility_record_sha256,
                "staging": attempt.name,
            }
            confirmed = {
                key: pending[key]
                for key in ("home", "previous", "candidate", "selection", "release")
            }
            if (
                _digest(confirmed) != expected_update
                or bundles.fingerprint(source) != pending["candidate"]
            ):
                raise DesktopServiceError("replacement_changed")
            # A retained intent precedes stop or exchange. Unfinished staging is
            # harmless and retained separately; it never authorizes replacement.
            write_bytes(root / "pending.json", json_bytes(pending))
        return _finish(paths, pending)


def _finish(paths: ServicePaths, pending: dict[str, object]) -> dict[str, object]:
    position = _positions(paths, pending)
    if position == "ready":
        selected = _require_registration(paths, digest=_manifest_digest(destination(paths)))
        if _digest(selected.payload()) != pending["selection"]:
            raise DesktopServiceError("replacement_changed")
        management._stop(paths)
        application.stop_foreground(paths)
        # Own the actual per-home runtime exclusion through the filesystem swap,
        # not merely a point-in-time observation that the old listener vanished.
        runtime_lock = _acquire_installed_runtime_lock(paths.home)
        try:
            bundles.require_unused(destination(paths))
            if load(paths) != selected or _positions(paths, pending) != "ready":
                raise DesktopServiceError("replacement_changed")
            _require_registration(paths, digest=selected.spec.expected_compatibility_record_sha256)
            runner.record(
                paths, "needs_attention", attempts=[], reason=runner.UPDATE_REVIEW_PENDING
            )
            bundles.swap(destination(paths), workspace(paths) / pending["staging"] / "Retained.app")
        finally:
            runtime_lock.close()
        if _positions(paths, pending) != "replaced":
            raise DesktopServiceError("replacement_unverified")
    # Reconcile an already completed swap without swapping again, stopping a
    # resumed instance, selecting the release, or clearing its review hold.
    attempt = workspace(paths) / pending["staging"]
    write_bytes(attempt / "receipt.json", json_bytes({"state": "replaced", "intent": pending}))
    (workspace(paths) / "pending.json").unlink()
    bundles.sync_directory(workspace(paths))
    return {"state": "replaced"}
