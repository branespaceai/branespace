"""Native distribution coordinates for explicitly configured Linux update feeds."""

import platform

DISTRIBUTIONS = {
    "apt": frozenset({"debian/13", "ubuntu/24.04", "ubuntu/26.04"}),
    "dnf": frozenset({"centos/10", "rhel/10.3"}),
}


def supports(owner: str, distribution: str | None, architecture: str) -> bool:
    return (
        distribution in DISTRIBUTIONS[owner]
        and architecture in {"arm64", "x86_64"}
        and (distribution != "rhel/10.3" or architecture == "x86_64")
    )


def host_distribution() -> str | None:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    return f"{release.get('ID', '')}/{release.get('VERSION_ID', '')}"
