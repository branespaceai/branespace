"""Native distribution coordinates for explicitly configured Linux update feeds."""

import platform

DISTRIBUTIONS = {
    "apt": frozenset({"debian/13", "ubuntu/24.04", "ubuntu/26.04"}),
    "dnf": frozenset({"centos/10"}),
}


def host_distribution() -> str | None:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    return f"{release.get('ID', '')}/{release.get('VERSION_ID', '')}"
