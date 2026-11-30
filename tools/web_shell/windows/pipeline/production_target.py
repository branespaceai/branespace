"""Bind an explicitly selected production Windows client target to the observed desktop bytes."""

import hashlib
import json
import re
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import validate_desktop_release_inputs
from branespace.app.runtime.web_shell.runtime_support import (
    RuntimeHost,
    require_supported_host,
    validate_profile,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from shell.runtime._web_shell_artifact import ArtifactError, validate_browser_coordinate
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.signing.production_recipe import ORIGIN

FEATURES = {
    "eventsource",
    "indexeddb_write",
    "same_origin_fetch",
    "secure_context",
    "webcrypto_ecdsa_p256",
}
OBSERVATIONS = {"passed", "indexeddb_survived_reload", "session_closed", "native_images_unchanged"}


def _refuse() -> None:
    raise ReleaseValidationError(
        "Production Windows target differs from the selected native client and release"
    )


def _exact(versions: dict, observed: str) -> bool:
    parts = observed.split(".")
    upper = ".".join([*parts[:-1], str(int(parts[-1]) + 1)])
    return versions == {"minimum": observed, "maximum_exclusive": upper}


def load(path: Path | None, sha256: str | None, core_commit: str, revision: int) -> dict | None:
    """The optional production input has its own origin, signer policy and independent digest."""
    if path is None and sha256 is None:
        return None
    if path is None or type(sha256) is not str or not re.fullmatch("[0-9a-f]{64}", sha256):
        _refuse()
    if path.is_symlink() or not 0 < path.stat().st_size <= 16384:
        _refuse()
    raw = read_regular_input(path, label="selected production Windows client target")
    if len(raw) > 16384 or hashlib.sha256(raw).hexdigest() != sha256:
        _refuse()
    try:
        target = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if (
            set(target)
            != {
                "schema",
                "qualified",
                "core_commit",
                "plugins_commit",
                "version",
                "revision",
                "signer_sha256",
                "profile",
                "browser_observation",
                "distribution",
            }
            or target["schema"] != "branespace.windows_client_release_target.v1"
            or target["qualified"] is not False
            or target["distribution"]
            != {"origin": ORIGIN, "channel": "production", "track": "stable"}
            or not re.fullmatch("[0-9a-f]{40}", core_commit)
            or target["core_commit"] != core_commit
            or not re.fullmatch("[0-9a-f]{40}", target["plugins_commit"])
            or not re.fullmatch(
                r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}", target["version"]
            )
            or type(target["revision"]) is not int
            or target["revision"] != revision
            or not 1 <= revision <= 9999
            or not re.fullmatch("[0-9a-f]{64}", target["signer_sha256"])
        ):
            _refuse()
        profile = validate_profile(target["profile"])
        observation = target["browser_observation"]
        identity = validate_browser_coordinate(observation["identity"], manifest_version=2)
        if (
            profile["architecture"] != "x86_64"
            or profile["operating_system"].get("kind") != "client"
            or profile["browser"]["name"] != "edge"
            or identity["name"] != "edge"
            or not _exact(profile["browser"]["versions"], identity["version"])
            or set(observation)
            != OBSERVATIONS | {"identity", "features", "qualified", "existing_profile_used"}
            or any(observation[key] is not True for key in OBSERVATIONS)
            or observation["qualified"] is not False
            or observation["existing_profile_used"] is not False
            or set(observation["features"]) != FEATURES
            or any(value is not True for value in observation["features"].values())
        ):
            _refuse()
    except (ArtifactError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise ReleaseValidationError("Invalid native Windows client target") from error
    return target


def verify_binding(target: dict, source: dict, core: dict, starter: bytes) -> None:
    """Verify the native lock and the actual Starter inventory named in both build inputs."""
    try:
        core = validate_desktop_release_inputs(core)
        host = dict(core["observed_host"])
        host["os_version"] = host.pop("operating_system_version")
        require_supported_host(target["profile"], RuntimeHost(**host))
        inventory = json.loads(starter, object_pairs_hook=json_object_without_duplicate_keys)
        plugins = inventory["plugins"]
        if (
            not _exact(target["profile"]["operating_system"]["versions"], host["os_version"])
            or core["release"]["version"] != target["version"]
            or core["source_pins"]["core"]["commit"] != source["core_commit"]
            or source["core_commit"] != target["core_commit"]
            or source["plugins_commit"] != target["plugins_commit"]
            or core["artifacts"]["starter_inventory"]["sha256"]
            != "sha256:" + hashlib.sha256(starter).hexdigest()
            or not plugins
            or not any(item["source"] == 0 for item in plugins.values())
            or not any(item["source"] != 0 for item in plugins.values())
            or any(
                type(item["source"]) is not int
                or item["source"] not in {0, 1, 2}
                or item["commit"]
                != target["core_commit" if item["source"] == 0 else "plugins_commit"]
                for item in plugins.values()
            )
        ):
            _refuse()
    except (KeyError, TypeError, ValueError) as error:
        raise ReleaseValidationError(
            "Production target does not match the observed desktop lock or Starter"
        ) from error


def verify_assembly(target: dict, envelope: dict, signer: str, host: RuntimeHost) -> None:
    require_supported_host(target["profile"], host)
    if (
        signer != target["signer_sha256"]
        or envelope.get("support_profile") != target["profile"]
        or envelope.get("browser") != target["browser_observation"]["identity"]
    ):
        raise ReleaseValidationError(
            "The production signer or sealed release differs from the native target"
        )
