"""Secret-free handoff membrane for independent Web Shell accessibility review."""

from __future__ import annotations

import hashlib
import os
import re
import sys
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from tools.compatibility.compatibility_primitives import canonical_json_bytes  # noqa: E402
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.process import run_captured_process_result  # noqa: E402
from tools.release_foundation.publication import publish_file_no_replace  # noqa: E402
from tools.web_shell.acceptance.accessibility_fixture import (  # noqa: E402
    ACCESSIBILITY_FIXTURE_SCENARIOS,
    prepare_accessibility_semantic_fixture,
)
from tools.web_shell.acceptance.agentic_ui import AgenticUi  # noqa: E402
from tools.web_shell.acceptance.live_activity_ollama import (  # noqa: E402
    ScriptedOllama,
    scripted_ollama,
)
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi  # noqa: E402
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext  # noqa: E402
from tools.web_shell.acceptance.web_shell_acceptance_contract import (  # noqa: E402
    WebShellAcceptanceError,
)
from tools.web_shell.accessibility.web_shell_accessibility_coordinates import (  # noqa: E402
    accessibility_review_coordinates,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (  # noqa: E402
    require_accessibility_review_coordinates,
    validate_probe_evidence_bytes,
)
from tools.web_shell.runtime_harness.browser import safari_phase  # noqa: E402
from tools.web_shell.runtime_harness.runtime import (  # noqa: E402
    InstalledWebShellWorkspace,
    installed_web_shell_workspace,
)

COORDINATES_FILENAME = "accessibility-coordinates.json"
ORDINARY_EVIDENCE_FILENAME = "ordinary-motion.json"
REDUCED_EVIDENCE_FILENAME = "reduced-motion.json"
_PROBE_SOURCE = REPOSITORY_ROOT / "tools/web_shell/accessibility/web_shell_accessibility_probe.py"
_PROBE_TIMEOUT_SECONDS = 180.0
_MAX_PROBE_OUTPUT_BYTES = 64 * 1024
_SESSION_ID = re.compile(r"[A-Za-z][A-Za-z0-9._:-]{0,254}\Z")
MotionConfirmation = Callable[[str], None]
ProbeRunner = Callable[[str, Mapping[str, str], str, Path, Path], None]


@dataclass(frozen=True, slots=True)
class AccessibilityPreparationIdentity:
    coordinates_sha256: str
    ordinary_probe_evidence_sha256: str
    reduced_probe_evidence_sha256: str
    ordinary_session_sha256: str
    reduced_session_sha256: str


def prepare_accessibility_review_inputs(
    context: AcceptanceContext,
    output_directory: Path,
    *,
    _confirm_motion_setting: MotionConfirmation | None = None,
    _probe_runner: ProbeRunner | None = None,
) -> AccessibilityPreparationIdentity:
    """Publish exact coordinates and run two fresh reviewer-controlled probes."""

    if type(context) is not AcceptanceContext:
        raise WebShellAcceptanceError("Web Shell accessibility preparation context is invalid")
    if context.artifact_workspace is None or context.installed_python is None:
        raise WebShellAcceptanceError("Web Shell accessibility preparation custody is unavailable")
    output = _require_empty_private_output_directory(output_directory)
    paths = {
        "coordinates": output / COORDINATES_FILENAME,
        "ordinary_motion": output / ORDINARY_EVIDENCE_FILENAME,
        "reduced_motion": output / REDUCED_EVIDENCE_FILENAME,
    }
    if any(path.exists() or path.is_symlink() for path in paths.values()):
        raise WebShellAcceptanceError("Web Shell accessibility preparation output was reused")
    coordinates = require_accessibility_review_coordinates(
        accessibility_review_coordinates(context)
    )
    coordinate_bytes = canonical_json_bytes(coordinates)
    _publish_private_file(paths["coordinates"], coordinate_bytes)
    confirm = (
        _confirm_genuine_motion_setting
        if _confirm_motion_setting is None
        else _confirm_motion_setting
    )
    runner = _run_fixed_probe_child if _probe_runner is None else _probe_runner
    _run_review_probes(
        context,
        coordinates=coordinates,
        coordinate_path=paths["coordinates"],
        ordinary_output=paths["ordinary_motion"],
        reduced_output=paths["reduced_motion"],
        confirm=confirm,
        runner=runner,
    )
    ordinary_raw = _capture_private_file(paths["ordinary_motion"])
    reduced_raw = _capture_private_file(paths["reduced_motion"])
    ordinary = validate_probe_evidence_bytes(
        ordinary_raw,
        expected_coordinates=coordinates,
    )
    reduced = validate_probe_evidence_bytes(
        reduced_raw,
        expected_coordinates=coordinates,
    )
    if (
        ordinary.get("motion_mode") != "ordinary_motion"
        or reduced.get("motion_mode") != "reduced_motion"
    ):
        raise WebShellAcceptanceError("Web Shell accessibility motion evidence differs")
    ordinary_session = _probe_session_digest(ordinary)
    reduced_session = _probe_session_digest(reduced)
    if ordinary_session == reduced_session:
        raise WebShellAcceptanceError("Web Shell accessibility probe session was reused")
    identity = AccessibilityPreparationIdentity(
        coordinates_sha256=_digest(coordinate_bytes),
        ordinary_probe_evidence_sha256=_digest(ordinary_raw),
        reduced_probe_evidence_sha256=_digest(reduced_raw),
        ordinary_session_sha256=ordinary_session,
        reduced_session_sha256=reduced_session,
    )
    _require_published_review_identity(output, identity)
    return identity


def _run_review_probes(
    context: AcceptanceContext,
    *,
    coordinates: Mapping[str, str],
    coordinate_path: Path,
    ordinary_output: Path,
    reduced_output: Path,
    confirm: MotionConfirmation,
    runner: ProbeRunner,
) -> None:
    model_id, model_digest = _locked_inference_coordinate(context)
    with (
        scripted_ollama(
            model_id=model_id, model_digest=model_digest, model_lock=context.lock
        ) as peer,
        installed_web_shell_workspace(context) as workspace,
    ):
        profile = workspace.prepare_ollama_agentic_profile(
            scripted_ollama_base_url=peer.base_url,
        )
        if profile.model_id != model_id or profile.endpoint_kind != "scripted_loopback":
            raise WebShellAcceptanceError("accessibility review profile was invalid")
        session_ids = _prepare_review_state(
            context,
            workspace=workspace,
            peer=peer,
            model_id=model_id,
        )
        modes = (
            ("ordinary_motion", ordinary_output),
            ("reduced_motion", reduced_output),
        )
        for (mode, output), session_id in zip(modes, session_ids, strict=True):
            confirm(mode)
            with workspace.launch() as product:
                _deliver_one_use_probe(
                    product.launch,
                    session_id=session_id,
                    coordinates=coordinates,
                    coordinate_path=coordinate_path,
                    motion_mode=mode,
                    output=output,
                    runner=runner,
                )
        provider = peer.observation()
        lifecycle = workspace.require_quiescent()
        if (
            provider.completed_scenario_count != len(ACCESSIBILITY_FIXTURE_SCENARIOS)
            or lifecycle.orphan_child_count != 0
            or lifecycle.orphan_listener_count != 0
        ):
            raise WebShellAcceptanceError("accessibility preparation lifecycle was invalid")


def _prepare_review_state(
    context: AcceptanceContext,
    *,
    workspace: InstalledWebShellWorkspace,
    peer: ScriptedOllama,
    model_id: str,
) -> tuple[str, str]:
    with safari_phase(context) as browser, workspace.launch() as product:
        product_ui = ProductUi(browser)
        product_ui.open(product.launch)
        try:
            ui = AgenticUi(browser)
            ui.wait_ready()
            ui.wait_session()
            ui.wait_authority_required()
            ui.authorize()
            session_ids = prepare_accessibility_semantic_fixture(
                ui,
                peer,
                model_id=model_id,
            )
            ordinary_session_id, reduced_session_id = session_ids[-2:]
            if (
                ui.session_id() != reduced_session_id
                or ordinary_session_id == reduced_session_id
                or len(set(session_ids)) != len(ACCESSIBILITY_FIXTURE_SCENARIOS)
            ):
                raise WebShellAcceptanceError("accessibility review session changed")
            product_ui.finish_session()
        except BaseException:
            with suppress(BaseException):
                browser.clear_origin_storage()
            raise
    return ordinary_session_id, reduced_session_id


def _deliver_one_use_probe(
    launch: object,
    *,
    session_id: str,
    coordinates: Mapping[str, str],
    coordinate_path: Path,
    motion_mode: str,
    output: Path,
    runner: ProbeRunner,
) -> None:
    if _SESSION_ID.fullmatch(session_id) is None:
        raise WebShellAcceptanceError("Web Shell accessibility review session is invalid")
    base = launch.url()
    parsed = urlsplit(base)
    if parsed.query or not parsed.fragment or parsed.path != "/":
        raise WebShellAcceptanceError("Web Shell accessibility product handoff is invalid")
    trusted_url = urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode({"session": session_id}),
            parsed.fragment,
        )
    )
    try:
        runner(trusted_url, coordinates, motion_mode, coordinate_path, output)
    except WebShellAcceptanceError:
        raise
    except BaseException as exc:
        raise WebShellAcceptanceError("Web Shell accessibility probe delivery failed") from exc
    finally:
        trusted_url = ""  # noqa: F841 - drop the only coordinator reference promptly


def _run_fixed_probe_child(
    trusted_url: str,
    coordinates: Mapping[str, str],
    motion_mode: str,
    coordinate_path: Path,
    output: Path,
) -> None:
    del coordinates
    try:
        result = run_captured_process_result(
            (
                sys.executable,
                "-I",
                "-B",
                str(_PROBE_SOURCE),
                "--motion-mode",
                motion_mode,
                "--coordinates",
                str(coordinate_path),
                "--output",
                str(output),
            ),
            cwd=REPOSITORY_ROOT,
            environment=_closed_probe_environment(output.parent),
            timeout_seconds=_PROBE_TIMEOUT_SECONDS,
            label="independent Web Shell accessibility probe",
            maximum_stdout_bytes=_MAX_PROBE_OUTPUT_BYTES,
            maximum_stderr_bytes=_MAX_PROBE_OUTPUT_BYTES,
            input_bytes=(trusted_url + "\n").encode("ascii"),
            child_umask=0o077,
        )
    except (UnicodeError, ReleaseValidationError) as exc:
        raise WebShellAcceptanceError("Web Shell accessibility probe failed closed") from exc
    if result.returncode != 0:
        raise WebShellAcceptanceError("Web Shell accessibility probe failed closed")
    validate_probe_evidence_bytes(_capture_private_file(output))


def _confirm_genuine_motion_setting(motion_mode: str) -> None:
    expected = f"{motion_mode} ready"
    instruction = (
        "Set macOS Reduce Motion OFF through System Settings, then type "
        if motion_mode == "ordinary_motion"
        else "Set macOS Reduce Motion ON through System Settings, then type "
    )
    prompt = f"{instruction}{expected!r}: ".encode()
    descriptor = -1
    try:
        descriptor = os.open(
            "/dev/tty",
            os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        os.write(descriptor, prompt)
        raw = os.read(descriptor, 256)
    except OSError as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility motion confirmation is unavailable"
        ) from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    try:
        confirmation = raw.decode("utf-8").rstrip("\n")
    except UnicodeError as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility motion confirmation is invalid"
        ) from exc
    if confirmation != expected:
        raise WebShellAcceptanceError("Web Shell accessibility motion was not confirmed")


def _locked_inference_coordinate(context: AcceptanceContext) -> tuple[str, str]:
    models = context.lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    if type(inference) is not dict:
        raise WebShellAcceptanceError("accessibility locked inference model is unavailable")
    model_id = inference.get("model_id")
    model_digest = inference.get("manifest_sha256")
    if (
        type(model_id) is not str
        or not model_id
        or model_id != model_id.strip()
        or len(model_id.encode("utf-8")) > 255
        or type(model_digest) is not str
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", model_digest)
    ):
        raise WebShellAcceptanceError("accessibility locked inference model is invalid")
    return model_id, model_digest[7:]


def _private_output_directory(path: Path) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError("Web Shell accessibility output path is invalid")
    try:
        resolved = path.resolve(strict=True)
        status = resolved.lstat()
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility output is unavailable") from exc
    if (
        resolved != path
        or not path.is_dir()
        or path.is_symlink()
        or status.st_uid != os.geteuid()
        or (status.st_mode & 0o777) != 0o700
    ):
        raise WebShellAcceptanceError("Web Shell accessibility output is unsafe")
    return resolved


def _require_empty_private_output_directory(path: Path) -> Path:
    output = _private_output_directory(path)
    try:
        names = os.listdir(output)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility output is unavailable") from exc
    if names:
        raise WebShellAcceptanceError("Web Shell accessibility preparation output was reused")
    return output


def _publish_private_file(path: Path, raw: bytes) -> None:
    stage = path.parent / f".{path.name}.stage-{os.getpid()}-{os.urandom(8).hex()}"
    descriptor = -1
    try:
        descriptor = os.open(
            stage,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        os.fchmod(descriptor, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WebShellAcceptanceError(
                    "Web Shell accessibility publication made no progress"
                )
            view = view[written:]
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        publish_file_no_replace(stage, path)
    except (OSError, ReleaseValidationError) as exc:
        raise WebShellAcceptanceError("Web Shell accessibility publication failed") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        with suppress(OSError):
            stage.unlink(missing_ok=True)


def _capture_private_file(path: Path) -> bytes:
    try:
        resolved = path.resolve(strict=True)
        status = resolved.lstat()
        if (
            resolved != path
            or not path.is_file()
            or path.is_symlink()
            or status.st_uid != os.geteuid()
            or status.st_nlink != 1
            or (status.st_mode & 0o777) != 0o600
            or not 1 <= status.st_size <= 2 * 1024 * 1024
        ):
            raise OSError("unsafe review file")
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            chunks: list[bytes] = []
            remaining = status.st_size
            while remaining:
                chunk = os.read(descriptor, min(1024 * 1024, remaining))
                if not chunk:
                    raise OSError("review file ended early")
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            after = os.fstat(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility output is unsafe") from exc
    if len(raw) != status.st_size or (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ) != (
        status.st_dev,
        status.st_ino,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    ):
        raise WebShellAcceptanceError("Web Shell accessibility output changed")
    return raw


def _require_published_review_identity(
    output_directory: Path,
    expected: AccessibilityPreparationIdentity,
) -> None:
    output = _private_output_directory(output_directory)
    expected_names = tuple(
        sorted(
            (
                COORDINATES_FILENAME,
                ORDINARY_EVIDENCE_FILENAME,
                REDUCED_EVIDENCE_FILENAME,
            ),
            key=os.fsencode,
        )
    )
    try:
        before = output.lstat()
        if tuple(sorted(os.listdir(output), key=os.fsencode)) != expected_names:
            raise OSError("unexpected review inventory")
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility review inventory is unsafe") from exc
    coordinates = _capture_private_file(output / COORDINATES_FILENAME)
    ordinary = _capture_private_file(output / ORDINARY_EVIDENCE_FILENAME)
    reduced = _capture_private_file(output / REDUCED_EVIDENCE_FILENAME)
    try:
        if tuple(sorted(os.listdir(output), key=os.fsencode)) != expected_names or _directory_state(
            output.lstat()
        ) != _directory_state(before):
            raise OSError("review inventory changed")
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility review inventory is unsafe") from exc
    if (
        _digest(coordinates) != expected.coordinates_sha256
        or _digest(ordinary) != expected.ordinary_probe_evidence_sha256
        or _digest(reduced) != expected.reduced_probe_evidence_sha256
        or _probe_session_digest(validate_probe_evidence_bytes(ordinary))
        != expected.ordinary_session_sha256
        or _probe_session_digest(validate_probe_evidence_bytes(reduced))
        != expected.reduced_session_sha256
    ):
        raise WebShellAcceptanceError("Web Shell accessibility review outputs changed")


def _directory_state(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_mtime_ns,
        status.st_ctime_ns,
        int(getattr(status, "st_flags", 0)),
    )


def _probe_session_digest(value: Mapping[str, object]) -> str:
    session = value.get("session")
    digest = session.get("session_id_sha256") if type(session) is dict else None
    if type(digest) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None:
        raise WebShellAcceptanceError("Web Shell accessibility session identity is invalid")
    return digest


def _closed_probe_environment(private_root: Path) -> dict[str, str]:
    return {
        "HOME": str(private_root),
        "LANG": "C",
        "LC_ALL": "C",
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
        "TMPDIR": str(private_root),
    }


def _digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


__all__ = (
    "AccessibilityPreparationIdentity",
    "COORDINATES_FILENAME",
    "ORDINARY_EVIDENCE_FILENAME",
    "REDUCED_EVIDENCE_FILENAME",
    "prepare_accessibility_review_inputs",
)
