"""Bind an explicitly selected production Windows client target to the observed desktop bytes."""

import hashlib
import json
import re
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import validate_desktop_release_inputs
from branespace.app.runtime.web_shell.runtime_support import (
    RuntimeHost,
    architecture,
    require_supported_host,
    validate_profile,
    version_in_range,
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


def load(
    path: Path | None, sha256: str | None, core_commit: str, revision: int, *, staging: bool = False
) -> dict | None:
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
    distribution = {"origin": ORIGIN, "channel": "production", "track": "stable"}
    if staging:
        distribution = json.loads(Path(__file__).with_name("rnd-target.json").read_bytes())[
            "distribution"
        ]
    try:
        target = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if (
            set(target) - {"starter_selection"}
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
            or target["distribution"] != distribution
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
        if "starter_selection" in target:
            selected = target["starter_selection"]
            commits = selected["source_commits"]
            if (
                set(selected) != {"inventory_sha256", "source_commits"}
                or not re.fullmatch("[0-9a-f]{64}", selected["inventory_sha256"])
                or type(commits) is not list
                or not 2 <= len(commits) <= 32
                or any(not re.fullmatch("[0-9a-f]{40}", commit) for commit in commits)
                or len(set(commits)) != len(commits)
                or commits[0] != core_commit
                or target["plugins_commit"] not in commits[1:]
            ):
                _refuse()
        profile = validate_profile(target["profile"])
        observation = target["browser_observation"]
        identity = validate_browser_coordinate(observation["identity"], manifest_version=2)
        if (
            profile["architecture"] not in {"x86_64", "arm64"}
            or identity["architecture"] != profile["architecture"]
            or profile["operating_system"].get("kind") != "client"
            or (
                "server_desktop_builds" in profile["operating_system"]
                and profile["operating_system"]["versions"]
                != {"minimum": "10.0.22631", "maximum_exclusive": "11.0"}
            )
            or profile["browser"]["name"] != "edge"
            or identity["name"] != "edge"
            or not version_in_range(profile["browser"]["versions"], identity["version"])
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


def select(
    production_path: Path | None,
    production_sha: str | None,
    core_commit: str,
    revision: int,
    *,
    staging_path: Path | None = None,
    staging_sha: str | None = None,
) -> dict | None:
    if staging_path is not None or staging_sha is not None:
        if production_path is not None or production_sha is not None:
            _refuse()
        return load(staging_path, staging_sha, core_commit, revision, staging=True)
    return load(production_path, production_sha, core_commit, revision)


def verify_binding(target: dict, source: dict, core: dict, starter: bytes) -> None:
    """Verify the native lock and the actual Starter inventory named in both build inputs."""
    try:
        core = validate_desktop_release_inputs(core)
        host = dict(core["observed_host"])
        if host["windows_kind"] != "client":
            _refuse()
        host["os_version"] = host.pop("operating_system_version")
        require_supported_host(target["profile"], RuntimeHost(**host))
        inventory = json.loads(starter, object_pairs_hook=json_object_without_duplicate_keys)
        plugins = inventory["plugins"]
        digest = hashlib.sha256(starter).hexdigest()
        commits = [target["core_commit"], target["plugins_commit"], target["plugins_commit"]]
        if "starter_selection" in target:
            selected = target["starter_selection"]
            commits = selected["source_commits"]
            if selected["inventory_sha256"] != digest or {
                item["source"] for item in plugins.values()
            } != set(range(len(commits))):
                _refuse()
        if (
            core["release"]["version"] != target["version"]
            or core["source_pins"]["core"]["commit"] != source["core_commit"]
            or source["core_commit"] != target["core_commit"]
            or source["plugins_commit"] != target["plugins_commit"]
            or core["artifacts"]["starter_inventory"]["sha256"] != "sha256:" + digest
            or not plugins
            or not any(item["source"] == 0 for item in plugins.values())
            or not any(item["source"] != 0 for item in plugins.values())
            or any(
                type(item["source"]) is not int
                or not 0 <= item["source"] < len(commits)
                or item["commit"] != commits[item["source"]]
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
        host.windows_kind != "client"
        or signer != target["signer_sha256"]
        or envelope.get("support_profile") != target["profile"]
        or envelope.get("browser") != target["browser_observation"]["identity"]
        or envelope.get("operating_system")
        != {
            "name": host.operating_system,
            "version": host.os_version,
            "architecture": architecture(host.architecture),
        }
    ):
        raise ReleaseValidationError(
            "The production signer or sealed release differs from the native target"
        )
