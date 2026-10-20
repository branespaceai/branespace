"""Native package labels and fixed paths; neither qualification nor publication authority."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

_VERSION = re.compile(
    r"((?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3}))"
    r"((?:a|b|rc)[1-9][0-9]{0,3})?"
)


@dataclass(frozen=True)
class PackageCoordinates:
    name: str = "branespace-rd"
    release_version: str | None = None
    revision: int | None = None

    def __post_init__(self):
        if self.name == "branespace-rd":
            valid = self.release_version is None and self.revision is None
        else:
            valid = (
                self.name == "branespace"
                and isinstance(self.release_version, str)
                and _VERSION.fullmatch(self.release_version) is not None
                and type(self.revision) is int
                and 1 <= self.revision <= 9999
            )
        if not valid:
            raise ReleaseValidationError(
                "Select Branespace's exact release version and package revision"
            )

    @property
    def native_version(self) -> str:
        if self.name == "branespace-rd":
            return "0.0.0"
        match = _VERSION.fullmatch(self.release_version)
        return match[1] + ("~" + match[2] if match[2] else "")

    @property
    def deb_version(self) -> str:
        return (
            "0.0.0~rd1"
            if self.name == "branespace-rd"
            else f"{self.native_version}-{self.revision}"
        )

    @property
    def rpm_release(self) -> str:
        return "0.rd1" if self.name == "branespace-rd" else str(self.revision)

    @property
    def target(self) -> Path:
        return Path("/opt") / self.name

    @property
    def command(self) -> Path:
        return Path("/usr/bin") / self.name

    @property
    def menu(self) -> Path:
        return Path("/usr/share/applications") / f"{self.name}.desktop"

    @property
    def apt_hook(self) -> Path:
        return Path("/usr/libexec") / f"{self.name}-apt"

    @property
    def apt_configuration(self) -> Path:
        return Path("/etc/apt/apt.conf.d") / f"60{self.name}"

    @property
    def dnf_plugin(self) -> Path:
        return Path("/usr/lib64/libdnf5/plugins") / f"{self.name}.so"

    @property
    def dnf_configuration(self) -> Path:
        return Path("/etc/dnf/libdnf5-plugins") / f"{self.name}.conf"

    def record(self) -> dict:
        return {
            **asdict(self),
            "deb_version": self.deb_version,
            "rpm_version": self.native_version,
            "rpm_release": self.rpm_release,
        }


RND_COORDINATES = PackageCoordinates()


def package_identity(facts: dict) -> PackageCoordinates:
    """Reconstruct only derived labels; an input record cannot nominate OS paths."""
    record = facts.get("package_coordinates")
    if record is None:
        return RND_COORDINATES
    try:
        selected = PackageCoordinates(record["name"], record["release_version"], record["revision"])
        if selected.record() != record:
            raise ValueError("Non-derived package coordinate")
        return selected
    except (KeyError, TypeError, ValueError) as error:
        raise ReleaseValidationError("Package coordinates are inconsistent") from error
