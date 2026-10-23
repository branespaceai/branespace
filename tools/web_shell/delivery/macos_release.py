"""Mac packaging labels derived from existing release coordinates, not a new lock."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from branespace.app.runtime.web_shell.installed_core import (
    DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
    WebShellReleaseError,
    release_observed_host,
)
from branespace.app.runtime.web_shell.runtime_support import validate_observations, validate_profile


class DeliveryError(ValueError):
    """An explicit packaging or delivery input is inconsistent or unsupported."""


@dataclass(frozen=True)
class MacOSRelease:
    version: str
    architecture: str
    os_version: str
    compatibility_sha256: str
    bundle_build: int
    os_maximum_exclusive: str | None = None

    def plist_values(self) -> dict[str, str]:
        values = {
            "CFBundleShortVersionString": re.split("a|b|rc", self.version, maxsplit=1)[0],
            "CFBundleVersion": str(self.bundle_build),
            "BranespaceReleaseVersion": self.version,
            "BranespaceArchitecture": self.architecture,
            "BranespaceTargetOSVersion": self.os_version,
            "BranespaceCompatibilitySHA256": self.compatibility_sha256,
            "LSMinimumSystemVersion": self.os_version,
        }
        if self.os_maximum_exclusive is not None:
            values["BranespaceRuntimeAdmission"] = "bounded-v2"
            values["BranespaceOSMaximumExclusive"] = self.os_maximum_exclusive
        return values


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DeliveryError("Release coordinates contain duplicate fields.")
        result[key] = value
    return result


def release_coordinates(
    record_bytes: bytes, lock_bytes: bytes, *, expected_digest: str, bundle_build: int
) -> MacOSRelease:
    """Project labels; the normal complete installed-release verifier is still required."""
    if (
        not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest)
        or "sha256:" + hashlib.sha256(record_bytes).hexdigest() != expected_digest
    ):
        raise DeliveryError("Compatibility record differs from the selected digest.")
    if type(bundle_build) is not int or not 1 <= bundle_build <= 9999:
        raise DeliveryError("Choose an explicit Apple bundle build number from 1 through 9999.")
    try:
        record = json.loads(record_bytes, object_pairs_hook=_object)
        lock = json.loads(lock_bytes, object_pairs_hook=_object)
        if (
            type(record["schema_version"]) is not int
            or (record["schema_id"], record["schema_version"])
            not in (
                ("branespace.web_shell_compatibility.v1", 1),
                ("branespace.web_shell_compatibility.v2", 2),
            )
            or record["core"]["compatibility_lock_sha256"]
            != "sha256:" + hashlib.sha256(lock_bytes).hexdigest()
        ):
            raise DeliveryError("Compatibility record does not bind these release coordinates.")
        if (
            lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID
            and record["schema_version"] != 2
        ):
            raise DeliveryError("Desktop release inputs require v2 coordinates.")
        version = lock["release"]["version"]
        host = release_observed_host(lock)
        os_envelope = record["envelope"]["operating_system"]
        if (
            host["operating_system"] != "macos"
            or os_envelope
            != {
                "name": "macos",
                "architecture": host["architecture"],
                "version": host["operating_system_version"],
            }
            or host["architecture"] not in {"arm64", "x86_64"}
            or not isinstance(version, str)
            or not re.fullmatch(
                r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:(?:a|b|rc)[1-9][0-9]{0,3})?", version
            )
            or not isinstance(host["operating_system_version"], str)
            or not re.fullmatch(
                r"[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?", host["operating_system_version"]
            )
        ):
            raise DeliveryError("Unsupported or inconsistent macOS release coordinates.")
        minimum = host["operating_system_version"]
        maximum = None
        if record["schema_version"] == 2:
            profile = validate_profile(record["envelope"]["support_profile"])
            validate_observations(profile=profile, envelope=record["envelope"], host=host)
            minimum = profile["operating_system"]["versions"]["minimum"]
            maximum = profile["operating_system"]["versions"]["maximum_exclusive"]
        elif "support_profile" in record["envelope"]:
            raise DeliveryError("Legacy coordinates cannot widen runtime support.")
        return MacOSRelease(
            version,
            host["architecture"],
            minimum,
            expected_digest,
            bundle_build,
            maximum,
        )
    except (KeyError, TypeError, ValueError, WebShellReleaseError) as error:
        if isinstance(error, DeliveryError):
            raise
        raise DeliveryError("Malformed macOS release coordinates.") from error
