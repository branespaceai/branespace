"""Explicit read-only application update discovery; never installation authority."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from branespace import __version__
from branespace.app.runtime.desktop import inputs
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.web_shell import installed_core, runtime_support

from . import linux_update_distribution
from .chocolatey_version import package_version as chocolatey_version

MAX_INDEX_BYTES = 65_536
MAX_RELEASES = 64
CHECK_TIMEOUT_SECONDS = 10.0
_VERSION = re.compile(
    r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})"
    r"(?:(a|b|rc)([1-9][0-9]{0,3}))?"
)
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_OWNERS = {
    "macos": {"direct", "homebrew"},
    "linux": {"apt", "dnf"},
    "windows": {"direct", "chocolatey"},
}


_CHECK_FAILURES = frozenset(
    {
        "update_configuration_invalid",
        "update_check_unavailable",
        "update_check_failed",
        "update_response_invalid",
        "update_metadata_invalid",
    }
)


class UpdateCheckError(ValueError):
    """Closed failure reason. Never include upstream bytes or local paths."""


def _object(value: object, fields: set[str]) -> dict:
    if type(value) is not dict or set(value) != fields:
        raise UpdateCheckError("update_metadata_invalid")
    return value


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise UpdateCheckError("update_metadata_invalid")
        result[key] = value
    return result


def _document(raw: bytes) -> dict:
    if not raw or len(raw) > MAX_INDEX_BYTES:
        raise UpdateCheckError("update_metadata_invalid")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except ValueError, UnicodeError, RecursionError:
        raise UpdateCheckError("update_metadata_invalid") from None
    if type(value) is not dict:
        raise UpdateCheckError("update_metadata_invalid")
    return value


def _version(value: object) -> tuple[int, ...]:
    match = _VERSION.fullmatch(value) if type(value) is str else None
    if match is None:
        raise UpdateCheckError("update_metadata_invalid")
    return (
        *map(int, match.group(1, 2, 3)),
        {"a": 0, "b": 1, "rc": 2, None: 3}[match[4]],
        int(match[5] or 0),
    )


def _revision(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 9999:
        raise UpdateCheckError("update_metadata_invalid")
    return value


def _digest(value: object) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise UpdateCheckError("update_metadata_invalid")
    return value


def _origin(value: object) -> str:
    if (
        type(value) is not str
        or len(value) > 512
        or not value.isascii()
        or any(c.isspace() for c in value)
    ):
        raise UpdateCheckError("update_configuration_invalid")
    try:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.path
            or url.query
            or url.fragment
            or url.geturl() != value
            or url.netloc != url.netloc.lower()
            or any(c in value for c in "%\\")
            or url.port == 0
        ):
            raise ValueError
        # Reject characters interpreted differently by HTTP and URL parsers.
        if not re.fullmatch(r"[a-z0-9.:[\]-]+", url.netloc):
            raise ValueError
        if url.port is not None and not 1 <= url.port <= 65535:
            raise ValueError
    except ValueError:
        raise UpdateCheckError("update_configuration_invalid") from None
    return value


@dataclass(frozen=True)
class Distribution:
    origin: str
    channel: str
    track: str
    platform: str
    architecture: str
    installation_owner: str
    version: str
    revision: int
    compatibility_sha256: str
    configuration_sha256: str
    signer_sha256: tuple[str, ...] = ()
    linux_distribution: str | None = None

    @property
    def index_url(self) -> str:
        return self.index_url_for(None)

    def index_url_for(self, host: runtime_support.RuntimeHost | None) -> str:
        base = f"{self.origin}/downloads/updates/v1/{self.track}/{self.platform}"
        if self.platform == "windows" and host and host.windows_kind == "server_desktop":
            base += "/server"
        elif self.linux_distribution is not None:
            base += f"/{self.installation_owner}/{self.linux_distribution}"
        return f"{base}/{self.architecture}.json"

    def matches_host(self, host: runtime_support.RuntimeHost) -> bool:
        return (
            host.operating_system == self.platform
            and runtime_support.architecture(host.architecture) == self.architecture
            and (
                self.platform != "windows"
                or host.windows_kind == "client"
                or (
                    host.windows_kind == "server_desktop"
                    and self.architecture == "x86_64"
                    and runtime_support.server_desktop_version(host.os_version)
                )
            )
            and (
                self.linux_distribution is None
                or linux_update_distribution.host_distribution() == self.linux_distribution
            )
        )


def read_distribution(resources: Path) -> Distribution | None:
    """Read protected application metadata, without resolving or opening a home."""
    inputs.directory(resources)
    try:
        metadata = resources / "distribution.json"
        # Optional-file absence is observed without following a link. The normal
        # protected reader still validates any existing bytes and their custody.
        metadata.lstat()
        raw = inputs.read_bytes(metadata)
    except FileNotFoundError:
        return None
    try:
        document = _document(raw)
        windows = document.get("platform") == "windows"
        value = _object(
            document,
            {
                "schema",
                "origin",
                "channel",
                "track",
                "platform",
                "architecture",
                "installation_owner",
                "version",
                "revision",
                "compatibility_sha256",
            }
            | ({"signer_sha256"} if windows else set())
            | ({"linux_distribution"} if "linux_distribution" in document else set()),
        )
        signers = value.get("signer_sha256", [])
        if windows and (
            type(signers) is not list
            or not 1 <= len(signers) <= 8
            or any(
                type(pin) is not str or re.fullmatch(r"[0-9a-f]{64}", pin) is None
                for pin in signers
            )
            or len(set(signers)) != len(signers)
        ):
            raise UpdateCheckError("update_configuration_invalid")
        if (
            value["schema"] != "branespace.application_distribution.v1"
            or type(value["platform"]) is not str
            or value["platform"] not in _OWNERS
            or type(value["installation_owner"]) is not str
            or value["installation_owner"] not in _OWNERS[value["platform"]]
            or value["architecture"] not in ("arm64", "x86_64")
            or value["channel"] not in ("staging", "production")
            or value["track"] not in ("stable", "preview")
        ):
            raise UpdateCheckError("update_configuration_invalid")
        _version(value["version"])
        _revision(value["revision"])
        _digest(value["compatibility_sha256"])
        scope = value.get("linux_distribution")
        if "linux_distribution" in value and (
            value["platform"] != "linux"
            or value["channel"] != "production"
            or type(scope) is not str
            or not linux_update_distribution.supports(
                value["installation_owner"], scope, value["architecture"]
            )
        ):
            raise UpdateCheckError("update_configuration_invalid")
        origin = _origin(value["origin"])
        desktop = inputs.read_json(resources / "desktop.json")
        record_raw = inputs.read_bytes(resources / "release/shell-compatibility.json")
        lock_raw = inputs.read_bytes(resources / "release/compatibility-lock.json")
        record, lock = _document(record_raw), _document(lock_raw)
        if lock.get("schema_id") == installed_core.DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
            host = installed_core.validate_desktop_release_inputs(lock)["observed_host"]
            if (
                host["operating_system"] != value["platform"]
                or host["architecture"] != value["architecture"]
            ):
                raise UpdateCheckError("update_configuration_invalid")
        if (
            desktop
            != {
                "schema": "branespace.desktop_app.v1",
                "compatibility_sha256": value["compatibility_sha256"],
            }
            or "sha256:" + hashlib.sha256(record_raw).hexdigest() != value["compatibility_sha256"]
            or record["core"]["compatibility_lock_sha256"]
            != "sha256:" + hashlib.sha256(lock_raw).hexdigest()
            or (record.get("schema_id"), record.get("schema_version"))
            != ("branespace.web_shell_compatibility.v2", 2)
            or type(record.get("schema_version")) is not int
            or lock.get("schema_id")
            not in (
                "branespace.release_compatibility_lock.v1",
                installed_core.DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
            )
            or type(lock.get("schema_version")) is not int
            or lock["schema_version"] != 1
            or lock["release"]["version"] != value["version"]
            or record["envelope"]["operating_system"]["name"] != value["platform"]
            or runtime_support.architecture(record["envelope"]["operating_system"]["architecture"])
            != value["architecture"]
        ):
            raise UpdateCheckError("update_configuration_invalid")
        return Distribution(
            origin,
            value["channel"],
            value["track"],
            value["platform"],
            value["architecture"],
            value["installation_owner"],
            value["version"],
            value["revision"],
            value["compatibility_sha256"],
            hashlib.sha256(raw).hexdigest(),
            tuple(signers),
            scope,
        )
    except KeyError, TypeError, ValueError, installed_core.WebShellReleaseError:
        raise UpdateCheckError("update_configuration_invalid") from None


def _package_version(owner: str, version: str, revision: int) -> str | None:
    if owner in {"apt", "dnf"}:
        # Both package managers order prereleases before the final version with '~'.
        native = re.sub(r"(a|b|rc)([0-9]+)$", r"~\1\2", version)
        return f"{native}-{revision}"
    if owner == "homebrew":
        return f"{version},{revision}"
    if owner == "chocolatey":
        return chocolatey_version(version, revision)
    return None  # Direct installers use the product version and a separate build number.


def installed_package_label() -> str | None:
    """Snapshot the running desktop package without checking for an update."""
    runtime = Path(sys.prefix)
    if runtime.name != "runtime" or runtime != Path(sys.base_prefix):
        return None
    try:
        distribution = read_distribution(runtime.parent)
    except DesktopServiceError, OSError, ValueError:
        return None
    if distribution is None or distribution.version != __version__:
        return None
    return (
        _package_version(
            distribution.installation_owner, distribution.version, distribution.revision
        )
        or f"{distribution.version} (build {distribution.revision})"
    )


def fetch_index(
    distribution: Distribution, host: runtime_support.RuntimeHost | None = None
) -> bytes:
    """Reuse the owned HTTPS worker for bounded DNS/TLS/response lifetime."""
    try:
        import httpx2

        from branespace.app.runtime.managed.issuer_transport import (
            BoundedHttpsTransport,
            ManagedHttpsError,
            ManagedHttpsResponseLimitExceeded,
            ManagedHttpsUpdateEncodingRejected,
        )
    except ImportError:
        raise UpdateCheckError("update_check_unavailable") from None
    # HTTP canonicalizes an explicit default port; compare the same URL spelling.
    expected = str(httpx2.URL(distribution.index_url_for(host)))

    def exact_endpoint(url: str) -> None:
        if url != expected:
            raise UpdateCheckError("update_check_failed")

    transport = None
    try:
        transport = BoundedHttpsTransport(
            validate_endpoint=exact_endpoint,
            ca_file=None,
            timeout_seconds=CHECK_TIMEOUT_SECONDS,
            profile="application_updates",
        )
        with httpx2.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=CHECK_TIMEOUT_SECONDS,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "User-Agent": "Branespace-Update-Check/1",
            },
        ) as client:
            response = client.get(expected)
    except ManagedHttpsResponseLimitExceeded, ManagedHttpsUpdateEncodingRejected:
        raise UpdateCheckError("update_response_invalid") from None
    except ManagedHttpsError, httpx2.HTTPError, OSError, ValueError:
        # Dispatch proves only a local worker handoff, never receipt by the server.
        if transport is None or not transport.dispatched:
            raise UpdateCheckError("update_check_unavailable") from None
        raise UpdateCheckError("update_check_failed") from None
    if (
        response.status_code != 200
        or response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
        or response.headers.get("content-encoding", "identity") != "identity"
        or not response.content
        or len(response.content) > MAX_INDEX_BYTES
    ):
        raise UpdateCheckError("update_response_invalid")
    return response.content


def _candidate(value: object, distribution: Distribution) -> dict:
    entry = _object(
        value,
        {
            "version",
            "revision",
            "compatibility_sha256",
            "support_profile",
            "installation_owner",
            "delivery",
            "package_version",
        },
    )
    version = _version(entry["version"])
    _revision(entry["revision"])
    _digest(entry["compatibility_sha256"])
    if distribution.track == "stable" and version[3] != 3:
        raise UpdateCheckError("update_metadata_invalid")
    if (
        type(entry["installation_owner"]) is not str
        or entry["installation_owner"] not in _OWNERS[distribution.platform]
    ):
        raise UpdateCheckError("update_metadata_invalid")
    support = runtime_support.validate_profile(entry["support_profile"])
    if (
        support["architecture"] != distribution.architecture
        or support["operating_system"]["name"] != distribution.platform
    ):
        raise UpdateCheckError("update_metadata_invalid")
    delivery = _object(entry["delivery"], {"path", "sha256", "bytes"})
    path = delivery["path"]
    if (
        type(path) is not str
        or not 1 <= len(path) <= 512
        or not path.startswith("/downloads/")
        or re.fullmatch(r"/[a-zA-Z0-9_./-]+", path) is None
        or any(part in {"", ".", ".."} for part in path.split("/")[1:])
        or type(delivery["bytes"]) is not int
        or not 1 <= delivery["bytes"] <= 2 * 1024**3
    ):
        raise UpdateCheckError("update_metadata_invalid")
    _digest(delivery["sha256"])
    if entry["package_version"] != _package_version(
        entry["installation_owner"], entry["version"], entry["revision"]
    ):
        raise UpdateCheckError("update_metadata_invalid")
    if distribution.platform == "macos":
        minimum = support["operating_system"]["versions"]["minimum"]
        managed = entry["installation_owner"] == "homebrew"
        filename = "homebrew/Branespace.dmg" if managed else "Branespace.dmg"
        expected = (
            f"/downloads/{entry['version']}/macos-{minimum}/{distribution.architecture}/"
            f"{entry['revision']}/{filename}"
        )
        if path != expected:
            raise UpdateCheckError("update_metadata_invalid")
    if distribution.platform == "linux":
        owner = entry["installation_owner"]
        base = f"/downloads/linux/{distribution.channel}/{owner}/"
        if distribution.linux_distribution is not None:
            folder, suffix = ("pool", "deb") if owner == "apt" else ("packages", "rpm")
            expected = (
                f"{base}{distribution.linux_distribution}/{distribution.architecture}/"
                f"{folder}/{delivery['sha256'].removeprefix('sha256:')}.{suffix}"
            )
            if owner != distribution.installation_owner or path != expected:
                raise UpdateCheckError("update_metadata_invalid")
        elif re.match(
            r"/downloads/linux/(?:staging|production)/(?:apt|dnf)/[^/]+/[^/]+/(?:arm64|x86_64)/",
            path,
        ):
            raise UpdateCheckError("update_metadata_invalid")
    return entry


def select_candidate(
    raw: bytes, distribution: Distribution, host: runtime_support.RuntimeHost
) -> dict | None:
    """Select an advisory offer only; the native installer must verify it afresh."""
    try:
        fields = {"schema", "channel", "track", "platform", "architecture", "releases"}
        if distribution.linux_distribution is not None:
            fields.add("linux_distribution")
        value = _object(_document(raw), fields)
        if (
            value["schema"] != "branespace.application_updates.v1"
            or value.get("linux_distribution") != distribution.linux_distribution
            or any(
                value[key] != getattr(distribution, key)
                for key in ("channel", "track", "platform", "architecture")
            )
            or type(value["releases"]) is not list
            or len(value["releases"]) > MAX_RELEASES
        ):
            raise UpdateCheckError("update_metadata_invalid")
        seen, choices = set(), []
        current = (_version(distribution.version), distribution.revision)
        for item in value["releases"]:
            candidate = _candidate(item, distribution)
            # A Server index must carry explicit Server support on every offer.
            # The original index stays readable by installed Windows clients.
            if distribution.platform == "windows" and (
                ("server_desktop_builds" in candidate["support_profile"]["operating_system"])
                != (host.windows_kind == "server_desktop")
            ):
                raise UpdateCheckError("update_metadata_invalid")
            coordinate = (
                candidate["installation_owner"],
                candidate["version"],
                candidate["revision"],
                candidate["compatibility_sha256"],
            )
            if coordinate in seen:
                raise UpdateCheckError("update_metadata_invalid")
            seen.add(coordinate)
            ordering = (_version(candidate["version"]), candidate["revision"])
            if (
                candidate["installation_owner"] != distribution.installation_owner
                or ordering <= current
            ):
                continue
            try:
                # A replacement carries its own Python; admission compares this
                # OS/ABI to that runtime, not to the old interpreter's patch level.
                target_host = replace(
                    host,
                    python_implementation="CPython",
                    python_version=candidate["support_profile"]["python"]["version"],
                )
                runtime_support.require_supported_host(candidate["support_profile"], target_host)
            except runtime_support.SupportProfileError:
                continue
            choices.append((ordering, candidate))
        if not choices:
            return None
        best = max(ordering for ordering, _ in choices)
        matches = [entry for ordering, entry in choices if ordering == best]
        if len(matches) != 1:
            raise UpdateCheckError("update_metadata_invalid")
        return matches[0]
    except KeyError, TypeError, ValueError, RecursionError:
        raise UpdateCheckError("update_metadata_invalid") from None


def proposal_digest(distribution: Distribution, candidate: dict) -> str:
    selection = json.dumps(
        {"configuration": distribution.configuration_sha256, "candidate": candidate},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(selection).hexdigest()


def select_update(resources: Path, *, expected_proposal: str | None) -> dict:
    """Recheck an accepted observation for the native installation owner.

    This is still read-only: it neither acquires candidate code nor interrupts
    an instance. The native owner must authenticate the selected bytes afresh.
    """
    try:
        if (
            type(expected_proposal) is not str
            or re.fullmatch(r"[0-9a-f]{64}", expected_proposal) is None
        ):
            raise UpdateCheckError("update_selection_changed")
        distribution = read_distribution(resources)
        if distribution is None:
            raise UpdateCheckError("update_configuration_invalid")
        host = runtime_support.current_host()
        if not distribution.matches_host(host):
            raise UpdateCheckError("update_configuration_invalid")
        candidate = select_candidate(fetch_index(distribution, host), distribution, host)
        if read_distribution(resources) != distribution:
            raise UpdateCheckError("update_configuration_invalid")
        if candidate is None or proposal_digest(distribution, candidate) != expected_proposal:
            raise UpdateCheckError("update_selection_changed")
        return {
            "state": "update_selection",
            "status": "selected",
            "proposal_sha256": expected_proposal,
            "configuration_sha256": distribution.configuration_sha256,
            "distribution": {
                "origin": distribution.origin,
                "channel": distribution.channel,
                "track": distribution.track,
                "platform": distribution.platform,
                "architecture": distribution.architecture,
                "installation_owner": distribution.installation_owner,
            },
            "candidate": candidate,
        }
    except UpdateCheckError as error:
        return {"state": "update_selection", "status": "failed", "reason": str(error)}
    except DesktopServiceError, OSError, ValueError, TypeError:
        return {
            "state": "update_selection",
            "status": "failed",
            "reason": "update_configuration_invalid",
        }


def check(resources: Path) -> dict:
    """Native public facts only; never start, stop, pair, install or open storage."""
    try:
        distribution = read_distribution(resources)
        if distribution is None:
            return {"state": "update_check", "status": "not_configured"}
        host = runtime_support.current_host()
        if not distribution.matches_host(host):
            return {"state": "update_check", "status": "unsupported"}
        candidate = select_candidate(fetch_index(distribution, host), distribution, host)
        # Replacement of protected inputs during a request invalidates the offer.
        if read_distribution(resources) != distribution:
            raise UpdateCheckError("update_configuration_invalid")
        result = {
            "state": "update_check",
            "status": "available" if candidate else "none",
            "installed_version": distribution.version,
            "installed_revision": distribution.revision,
            "checked_at": int(time.time()),
        }
        if candidate:
            result.update(
                available_version=candidate["version"],
                available_revision=candidate["revision"],
                proposal_sha256=proposal_digest(distribution, candidate),
            )
        return result
    except UpdateCheckError as error:
        return {"state": "update_check", "status": "failed", "reason": str(error)}
    except DesktopServiceError, OSError, ValueError, TypeError:
        return {
            "state": "update_check",
            "status": "failed",
            "reason": "update_configuration_invalid",
        }


def clean_check_observation(value: dict) -> dict:
    failure = {"state": "update_check", "status": "failed"}
    status = value.get("status")
    if type(status) is not str or status not in {
        "available",
        "none",
        "unsupported",
        "not_configured",
        "failed",
    }:
        return failure
    result = {"state": "update_check", "status": status}
    reason = value.get("reason")
    if status == "failed" and type(reason) is str and reason in _CHECK_FAILURES:
        result["reason"] = reason
    if status not in {"available", "none"}:
        return result
    fields = ["installed_version", "installed_revision", "checked_at"]
    if status == "available":
        fields += ["available_version", "available_revision"]
    for field in fields:
        item = value.get(field)
        valid = (
            type(item) is str
            and re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:(?:a|b|rc)[0-9]{1,4})?", item)
            if field.endswith("version")
            else type(item) is int and 0 < item < (253402300800 if field == "checked_at" else 10000)
        )
        if not valid:
            return failure
        result[field] = item
    if status == "available":
        proposal = value.get("proposal_sha256")
        if type(proposal) is not str or re.fullmatch(r"[0-9a-f]{64}", proposal) is None:
            return failure
        result["proposal_sha256"] = proposal
    return result
