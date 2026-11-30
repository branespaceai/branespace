"""Prepare and check owner-selected Linux application update configuration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from branespace.app.runtime.desktop import inputs
from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
from branespace.app.runtime.inspection import linux_update_distribution
from branespace.app.runtime.inspection.application_updates import _origin, read_distribution
from branespace.app.runtime.web_shell.runtime_support import architecture
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_coordinates import PackageCoordinates

OWNERS = {"deb": "apt", "rpm": "dnf"}


def require_selection(
    application: Path, identity: PackageCoordinates, package_format: str | None = None
) -> None:
    """An optional installed distribution must agree with its native package."""
    if package_format is not None and package_format not in OWNERS:
        raise ReleaseValidationError("Choose deb or rpm for Linux update configuration")
    try:
        selected = read_distribution(application)
        if selected is None:
            return
        if (
            identity.name != "branespace"
            or selected.platform != "linux"
            or selected.version != identity.release_version
            or selected.revision != identity.revision
            or (
                package_format is not None and selected.installation_owner != OWNERS[package_format]
            )
            or (
                package_format is not None
                and selected.linux_distribution is not None
                and selected.linux_distribution != linux_update_distribution.host_distribution()
            )
        ):
            raise ValueError("Package selection differs")
    except ValueError, OSError, DesktopServiceError:
        raise ReleaseValidationError(
            "Linux update configuration differs from the selected package"
        ) from None


def write_distribution(
    application: Path,
    configuration: dict,
    *,
    identity: PackageCoordinates,
    package_format: str,
) -> dict:
    """Explicit preparation only: no request, acquisition, installation or database."""
    if (
        package_format not in OWNERS
        or identity.name != "branespace"
        or type(configuration) is not dict
        or set(configuration) != {"origin", "channel", "track"}
        or configuration["channel"] not in ("staging", "production")
        or configuration["track"] not in ("stable", "preview")
    ):
        raise ReleaseValidationError("Select an explicit Linux distribution and package revision")
    try:
        origin = _origin(configuration["origin"])
        record_raw = inputs.read_bytes(application / "release/shell-compatibility.json")
        record = json.loads(record_raw)
        lock = inputs.read_json(application / "release/compatibility-lock.json")
        host = record["envelope"]["operating_system"]
        if host["name"] != "linux" or lock["release"]["version"] != identity.release_version:
            raise ValueError
        value = {
            "schema": "branespace.application_distribution.v1",
            "origin": origin,
            "channel": configuration["channel"],
            "track": configuration["track"],
            "platform": "linux",
            "architecture": architecture(host["architecture"]),
            "installation_owner": OWNERS[package_format],
            "version": identity.release_version,
            "revision": identity.revision,
            "compatibility_sha256": "sha256:" + hashlib.sha256(record_raw).hexdigest(),
        }
        if configuration["channel"] == "production":
            scope = linux_update_distribution.host_distribution()
            if linux_update_distribution.supports(
                OWNERS[package_format], scope, value["architecture"]
            ):
                value["linux_distribution"] = scope
            elif package_format == "deb":
                raise ValueError("Unsupported native APT distribution")
            elif scope is not None and scope.partition("/")[0] in {"centos", "rhel"}:
                raise ValueError("Unsupported native enterprise RPM distribution or architecture")
    except KeyError, TypeError, ValueError, OSError, DesktopServiceError:
        raise ReleaseValidationError("The selected Linux distribution inputs are invalid") from None
    # No-clobber and idempotent for identical inputs. Any incomplete preparation
    # stays visible and cannot pass package preparation/inspection.
    write_bytes(
        application / "distribution.json", (json.dumps(value, sort_keys=True) + "\n").encode()
    )
    require_selection(application, identity, package_format)
    return value
