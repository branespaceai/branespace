"""Explicit same-user app replacement before the separate installed update review."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import stat
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.custody.registration_update import require_no_registration_update
from branespace.app.runtime.inspection import previous_workspace
from branespace.app.runtime.inspection.application_updates import read_distribution
from branespace.app.runtime.web_shell.installed_endpoints import (
    WEB_SHELL_RUNTIME_LOCK_FILENAME,
    _acquire_installed_runtime_lock,
)
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from . import application, bundles, inputs, management, runner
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
from .selection import (
    DesktopSelection,
    ServicePaths,
    load,
    parse,
    require_no_login_definition,
    save,
    update_only,
    workspace_definition,
)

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


def can_review_legacy_workspace(paths) -> bool:
    if sys.platform != "darwin" or paths.platform != "darwin":
        return False
    import pwd

    if not (
        os.getuid() != 0
        and os.getuid() == os.geteuid()
        and os.getgid() == os.getegid()
        and paths.user_home == Path(pwd.getpwuid(os.getuid()).pw_dir)
        and paths.home == paths.user_home / ".branespace"
        and not os.path.lexists(paths.selection)
    ):
        return False
    target = destination(paths)
    if os.path.lexists(target.parent / f".{target.name}.branespace-update-pending"):
        return False  # The existing application repair retains its prior enrollment.
    metadata = load_installed_runtime_metadata(paths.home)
    return metadata is not None and metadata.initial_pairing_issued


def _verify_legacy_applications(target, worker, paths):
    previous, candidate = [read_distribution(p / "Contents/Resources") for p in (target, worker)]
    if (
        not previous
        or not candidate
        or (
            previous.installation_owner != "direct"
            or previous.platform != "macos"
            or previous.revision >= candidate.revision
            or any(
                getattr(previous, field) != getattr(candidate, field)
                for field in (
                    "version",
                    "origin",
                    "channel",
                    "track",
                    "platform",
                    "architecture",
                    "installation_owner",
                )
            )
        )
    ):
        raise DesktopServiceError("replacement_unverified")
    trusted = plistlib.loads(inputs.read_bytes(worker / "Contents/Info.plist"))
    team = trusted.get("BranespaceDeveloperTeamID")
    if type(team) is not str or not re.fullmatch(r"[A-Z0-9]{10}", team):
        raise DesktopServiceError("replacement_unverified")
    requirement = (
        "=anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists "
        "and certificate leaf[field.1.2.840.113635.100.6.1.13] exists "
        f'and certificate leaf[subject.OU] = "{team}" and identifier "ai.branespace.desktop"'
    )
    for app in (worker, target):
        bundles.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", requirement, str(app)],
            user_home=paths.user_home,
            timeout=90,
        )
    return previous


def _review_legacy(paths, spec, *, confirm):
    from branespace.app.runtime.custody.direct_update import _candidate, _running, _target

    if not can_review_legacy_workspace(paths) or spec.app_home != paths.home:
        raise DesktopServiceError("update_selection_changed")
    target, worker = _target(paths), _candidate(paths, spec)
    require_no_registration_update(paths)
    if os.path.lexists(target.parent / f".{target.name}.branespace-update-pending"):
        raise DesktopServiceError("update_incomplete")
    if _running(paths, existing_lock_only=True):
        raise DesktopServiceError("foreground_runtime_active")
    old = target / "Contents/Resources"
    original, candidate = bundles.fingerprint(target), bundles.fingerprint(worker)
    prior = _verify_legacy_applications(target, worker, paths)
    prior_binding = capture_settled_binding(paths.home)
    if (
        prior_binding.provider_id != previous_workspace.BUNDLED_SQLITE_PROVIDER
        or prior_binding.profile != previous_workspace.FULL_CORE_PROFILE
        or prior_binding.destination_digest is not None
    ):
        raise DesktopServiceError("legacy_workspace_unavailable")
    database_path = paths.home / prior_binding.destination
    directory(database_path.parent, private=True)
    identity = database_path.lstat()
    if (
        not stat.S_ISREG(identity.st_mode)
        or identity.st_uid != os.getuid()
        or identity.st_nlink != 1
    ):
        raise DesktopServiceError("legacy_workspace_unavailable")
    python = old / "runtime/bin/python3.14"
    observer = Path(previous_workspace.__file__)
    try:
        raw = bundles.run(
            [str(python), "-I", "-B", str(observer), str(old), str(paths.home)],
            user_home=paths.user_home,
            timeout=120,
        )
    except DesktopServiceError as error:
        raise DesktopServiceError("legacy_workspace_unavailable") from error
    proof = json.loads(raw)
    if (
        type(proof) is not dict
        or set(proof) != {"selection", "origin", "binding", "pairings"}
        or type(proof["pairings"]) is not str
        or not re.fullmatch(r"[a-f0-9]{64}", proof["pairings"])
    ):
        raise DesktopServiceError("legacy_workspace_unavailable")
    selected = parse(proof["selection"])
    metadata = load_installed_runtime_metadata(paths.home)
    binding = capture_settled_binding(paths.home)

    if (
        metadata is None
        or not metadata.initial_pairing_issued
        or selected.installation_id != metadata.installation_id
        or selected.interpreter != python
        or selected.spec.app_home != paths.home
        or selected.spec.expected_compatibility_record_sha256 != prior.compatibility_sha256
        or selected.spec.plugin_source_roots != (old / "plugins",)
        or any(
            getattr(selected.spec, field) != old / "release" / name
            for field, name in application.RELEASE_FILES.items()
        )
        or proof["origin"] != metadata.shell_origin
        or prior_binding != binding
        or not os.path.samestat(identity, database_path.lstat())
        or proof["binding"] != hashlib.sha256(binding.to_bytes()).hexdigest()
        or bundles.fingerprint(worker) != candidate
        or bundles.fingerprint(target) != original
    ):
        raise DesktopServiceError("update_selection_changed")
    require_no_login_definition(paths, selected)
    # An interrupted consent can leave exactly this one immutable marker. A
    # fresh review and click can complete it; any other marker fails closed.
    update_only(paths, selected)
    digest = hashlib.sha256(
        json_bytes(
            {
                "purpose": "remember_direct_mac_workspace",
                "previous": original,
                "candidate": candidate,
                "workspace": proof,
                "database": [identity.st_dev, identity.st_ino],
            }
        )
    ).hexdigest()
    if confirm is None:
        return {"state": "workspace_review_required", "expected_update": digest}
    if confirm != digest:
        raise DesktopServiceError("update_selection_changed")
    write_bytes(paths.update_only, workspace_definition(paths, selected))
    save(paths, selected)
    return {"state": "workspace_remembered"}


def review_legacy_workspace(paths, spec, *, expected=None):
    if not can_review_legacy_workspace(paths) or (
        expected is not None and not re.fullmatch(r"[0-9a-f]{64}", expected)
    ):
        raise DesktopServiceError("update_selection_changed")
    with ExitStack() as held:
        if expected is not None:
            paths.prepare(login=False)
            held.enter_context(registration_locked(paths.directory.parent))
            held.enter_context(locked(paths.directory / "operator.lock"))
            guard = (paths.home / "config" / WEB_SHELL_RUNTIME_LOCK_FILENAME).lstat()
            if (
                not stat.S_ISREG(guard.st_mode)
                or stat.S_IMODE(guard.st_mode) != 0o600
                or guard.st_uid != os.getuid()
                or guard.st_nlink != 1
            ):
                raise DesktopServiceError("legacy_workspace_unavailable")
            held.enter_context(_acquire_installed_runtime_lock(paths.home))
        try:
            held.enter_context(personal_storage_maintenance(paths.home, require_existing=True))
        except CoreStorageUnavailable as error:
            raise DesktopServiceError("update_postponed") from error
        return _review_legacy(paths, spec, confirm=expected)


def remember_update_workspace(paths, spec, *, expected):
    if type(expected) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise DesktopServiceError("update_selection_changed")
    return review_legacy_workspace(paths, spec, expected=expected)
