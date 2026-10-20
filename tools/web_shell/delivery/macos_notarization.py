"""Submit one exact Mac image, observe its Apple job, and staple a separate copy.

Owner-operated preparation only: credentials stay in Keychain, an uncertain
submission is never repeated, and no result authorizes publication or a release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from branespace.app.runtime.desktop.files import (  # noqa: E402
    DesktopServiceError,
    directory,
    json_bytes,
    read_json,
    write_bytes,
)
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.process import run_captured_process_result  # noqa: E402
from tools.web_shell.delivery.macos_package import IMAGE_ID  # noqa: E402
from tools.web_shell.distribution.macos_python import DeveloperID  # noqa: E402

SCHEMA = "branespace.macos_notarization_preparation.v1"


def _new(path: Path) -> None:
    directory(path.parent)
    path.mkdir(mode=0o700)  # Existing or uncertain attempts are never reused for submission.
    directory(path, private=True)
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _image(path: Path, destination: Path | None = None) -> dict:
    directory(path.parent)
    if path.suffix != ".dmg":
        raise ReleaseValidationError("Select a disk image")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or before.st_mode & 0o7022
            or before.st_nlink != 1
            or not 0 < before.st_size <= 2 * 1024**3
        ):
            raise ReleaseValidationError("Image custody or size is invalid")
        output = None
        digest = hashlib.sha256()
        try:
            if destination is not None:
                output = os.fdopen(
                    os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
                )
            remaining = before.st_size
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ReleaseValidationError("Image changed while capturing bytes")
                digest.update(chunk)
                if output is not None:
                    output.write(chunk)
                remaining -= len(chunk)
            if stream.read(1):
                raise ReleaseValidationError("Image grew while capturing bytes")
            keys = (
                "st_dev",
                "st_ino",
                "st_mode",
                "st_uid",
                "st_nlink",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
            )
            if any(
                getattr(before, key) != getattr(after, key)
                for after in (os.fstat(stream.fileno()), path.lstat())
                for key in keys
            ):
                raise ReleaseValidationError("Image changed while capturing bytes")
            if output is not None:
                output.flush()
                os.fsync(output.fileno())
        finally:
            if output is not None:
                output.close()
    return {"sha256": digest.hexdigest(), "size": before.st_size}


def _call(arguments: list[str], *, workspace: Path, label: str, timeout: int = 60) -> bytes:
    result = run_captured_process_result(
        arguments,
        cwd=workspace,
        environment={
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "C",
        },
        timeout_seconds=timeout,
        label=label,
        input_bytes=b"",
        maximum_stdout_bytes=4 * 1024**2,
        maximum_stderr_bytes=1024**2,
        child_umask=0o077,
    )
    if result.returncode:
        # Native output may include account details. Persist only closed facts.
        raise ReleaseValidationError(f"{label} did not succeed; inspect this retained attempt")
    return result.stdout


def _json(raw: bytes) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ReleaseValidationError("Apple response has duplicate fields")
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError) as error:
        raise ReleaseValidationError("Apple response is not valid JSON") from error
    if type(value) is not dict:
        raise ReleaseValidationError("Apple response is not an object")
    return value


def _identifier(value) -> str:
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError) as error:
        raise ReleaseValidationError("Apple submission identity is invalid") from error
    return value


def submit(
    *, image: Path, expected_sha256: str, attempt: Path, signing: DeveloperID, profile: str
) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256) or not re.fullmatch(
        r"[A-Za-z0-9_.-]{1,128}", profile
    ):
        raise ReleaseValidationError("Select an exact image digest and Keychain profile reference")
    if _image(image)["sha256"] != expected_sha256:
        raise ReleaseValidationError("Selected image digest differs")
    _new(attempt)
    copied = attempt / "submitted.dmg"
    facts = _image(image, copied)
    if facts["sha256"] != expected_sha256 or _image(copied) != facts:
        raise ReleaseValidationError("Image changed during private capture")
    signing.verify_signature(
        copied, workspace=attempt, label="submission-image", identifier=IMAGE_ID
    )
    if _image(copied) != facts:
        raise ReleaseValidationError("Image changed during signature verification")
    intent = {
        "schema": SCHEMA,
        "image": facts,
        "signing": {"certificate_sha1": signing.certificate_sha1, "team_id": signing.team_id},
        "profile": profile,
    }
    write_bytes(attempt / "intent.json", json_bytes(intent))
    write_bytes(
        attempt / "submission-intent.json", json_bytes({"state": "submission_may_have_started"})
    )
    try:
        response = _json(
            _call(
                [
                    "/usr/bin/xcrun",
                    "notarytool",
                    "submit",
                    str(copied),
                    "--keychain-profile",
                    profile,
                    "--output-format",
                    "json",
                    "--no-wait",
                ],
                workspace=attempt,
                label="notary-submit",
                timeout=180,
            )
        )
        submission = {"id": _identifier(response.get("id"))}
        write_bytes(attempt / "submission.json", json_bytes(submission))
    except BaseException:
        write_bytes(
            attempt / "submission-unknown.json",
            json_bytes({"state": "outcome_unknown", "resubmit": False}),
        )
        raise
    if _image(copied) != facts:
        raise ReleaseValidationError(
            "Submitted image changed; retain this Apple job for inspection"
        )
    return {
        **submission,
        "state": "submitted",
        "release_qualified": False,
        "publication_eligible": False,
    }


def _attempt(path: Path) -> tuple[dict, str, DeveloperID]:
    directory(path, private=True)
    intent = read_json(path / "intent.json")
    if set(intent) != {"schema", "image", "signing", "profile"} or intent["schema"] != SCHEMA:
        raise ReleaseValidationError("Notarization attempt is invalid")
    if not isinstance(intent["profile"], str) or not re.fullmatch(
        r"[A-Za-z0-9_.-]{1,128}", intent["profile"]
    ):
        raise ReleaseValidationError("Keychain profile reference is invalid")
    signing = DeveloperID(**intent["signing"])
    if _image(path / "submitted.dmg") != intent["image"]:
        raise ReleaseValidationError("Retained submitted bytes changed")
    submission = read_json(path / "submission.json")
    if set(submission) != {"id"}:
        raise ReleaseValidationError("Submission receipt is invalid")
    return intent, _identifier(submission["id"]), signing


def inspect(attempt: Path) -> dict:
    intent, identity, _ = _attempt(attempt)
    arguments = ["--keychain-profile", intent["profile"], "--output-format", "json"]
    response = _json(
        _call(
            ["/usr/bin/xcrun", "notarytool", "info", identity, *arguments],
            workspace=attempt,
            label="notary-info",
        )
    )
    status = response.get("status")
    if (
        response.get("id") != identity
        or not isinstance(status, str)
        or status
        not in {
            "In Progress",
            "Accepted",
            "Invalid",
            "Rejected",
        }
    ):
        raise ReleaseValidationError("Apple status does not identify this submission")
    result = {
        "id": identity,
        "status": status,
        "submitted_image_sha256": intent["image"]["sha256"],
        "release_qualified": False,
        "publication_eligible": False,
    }
    if status == "Accepted":
        log = _json(
            _call(
                ["/usr/bin/xcrun", "notarytool", "log", identity, *arguments],
                workspace=attempt,
                label="notary-log",
            )
        )
        if (
            log.get("jobId") != identity
            or log.get("status") != "Accepted"
            or log.get("sha256") != intent["image"]["sha256"]
        ):
            raise ReleaseValidationError("Apple acceptance does not bind the exact submitted bytes")
        issues = log.get("issues")
        if issues is not None and type(issues) is not list:
            raise ReleaseValidationError("Apple issue inventory is invalid")
        result["issue_count"] = len(issues or [])
    write_bytes(attempt / ("observation-" + str(uuid4()) + ".json"), json_bytes(result))
    return result


def finish(*, attempt: Path, output: Path) -> dict:
    observed = inspect(attempt)
    if observed["status"] != "Accepted":
        raise ReleaseValidationError("The existing Apple job has not accepted this image")
    intent, identity, signing = _attempt(attempt)
    _new(output)
    image = output / "Branespace.dmg"
    if _image(attempt / "submitted.dmg", image) != intent["image"]:
        raise ReleaseValidationError("Submitted image changed before stapling")
    write_bytes(
        output / "stapling-intent.json",
        json_bytes({"id": identity, "submitted_image": intent["image"]}),
    )
    _call(["/usr/bin/xcrun", "stapler", "staple", str(image)], workspace=output, label="staple")
    stapled = _image(image)
    _call(
        ["/usr/bin/xcrun", "stapler", "validate", str(image)],
        workspace=output,
        label="staple-validate",
    )
    signing.verify_signature(image, workspace=output, label="stapled-image", identifier=IMAGE_ID)
    if (
        _call(["/usr/sbin/spctl", "--status"], workspace=output, label="gatekeeper-status")
        != b"assessments enabled\n"
    ):
        raise ReleaseValidationError("Gatekeeper must remain enabled")
    raw = _call(
        [
            "/usr/sbin/spctl",
            "--assess",
            "--type",
            "open",
            "--context",
            "context:primary-signature",
            "--ignore-cache",
            "--no-cache",
            "--raw",
            str(image),
        ],
        workspace=output,
        label="gatekeeper",
    )
    import plistlib

    verdict = plistlib.loads(raw)
    if (
        type(verdict) is not dict
        or verdict.get("assessment:verdict") is not True
        or type(verdict.get("assessment:authority")) is not dict
        or verdict.get("assessment:authority", {}).get("assessment:authority:source")
        != "Notarized Developer ID"
    ):
        raise ReleaseValidationError("Gatekeeper did not confirm a notarized Developer ID image")
    if _image(image) != stapled:
        raise ReleaseValidationError("Stapled image changed during verification")
    result = {
        **observed,
        "state": "stapled_verified",
        "submitted_image": intent["image"],
        "image": stapled,
        "team_id": signing.team_id,
    }
    write_bytes(output / "result.json", json_bytes(result))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("submit", help="Submit once into a new private attempt")
    start.add_argument("--image", type=Path, required=True)
    start.add_argument("--expected-sha256", required=True)
    start.add_argument("--signing-identity", required=True)
    start.add_argument("--team-id", required=True)
    start.add_argument("--keychain-profile", required=True)
    for name in ("inspect", "finish"):
        selected = commands.add_parser(name)
        if name == "finish":
            selected.add_argument("--output", type=Path, required=True)
    for selected in (start, *[commands.choices[name] for name in ("inspect", "finish")]):
        selected.add_argument("--attempt", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Run native notarization preparation on macOS")
    try:
        if args.command == "submit":
            result = submit(
                image=args.image,
                expected_sha256=args.expected_sha256,
                attempt=args.attempt,
                signing=DeveloperID(args.signing_identity, args.team_id),
                profile=args.keychain_profile,
            )
        elif args.command == "inspect":
            result = inspect(args.attempt)
        else:
            result = finish(attempt=args.attempt, output=args.output)
    except OSError, ValueError, TypeError, DesktopServiceError, ReleaseValidationError:
        print(
            "Notarization preparation stopped. Retain this attempt and inspect its recorded job; "
            "do not repeat an uncertain submission.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
