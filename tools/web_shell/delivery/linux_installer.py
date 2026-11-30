"""Render an explicit-version APT/DNF bootstrap; no signing or publication.

Repository publication must separately admit the complete application release and
package coordinates. This renderer consumes owner-selected channel pins; it never
discovers a signing key or a latest version from the feed it will trust.
"""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path
from urllib.parse import urlsplit

# This fixed program reads only ID and VERSION_ID from the installed distribution.
OS_RELEASE_AWK = r"""# Read only the two os-release identifiers used to select an authenticated feed.
/^(ID|VERSION_ID)=/ {
    name = substr($0, 1, index($0, "=") - 1)
    value = substr($0, index($0, "=") + 1)
    quote = substr(value, 1, 1)
    if (quote == "\"" || quote == sprintf("%c", 39)) {
        if (length(value) < 2 || substr(value, length(value), 1) != quote) bad = 1
        value = substr(value, 2, length(value) - 2)
    }
    if (value !~ /^[a-z0-9][a-z0-9._-]*$/ || name in values) bad = 1
    values[name] = value
}
END {
    if (bad || !("ID" in values) || !("VERSION_ID" in values)) exit 1
    print values["ID"] "/" values["VERSION_ID"]
}
"""


def render_installer(
    *,
    channel: str,
    base_url: str,
    fingerprint: str,
    architecture: str,
    release_version: str,
    deb_version: str,
    rpm_version: str,
    rpm_release: str,
    package: str = "branespace",
    apt_distributions: tuple[str, ...] = (),
    dnf_distributions: tuple[str, ...] = (),
    generic_feeds: tuple[str, ...] | None = None,
) -> str:
    """Pin one release/architecture and one channel, without executing inputs."""
    if channel not in {"staging", "production"}:
        raise ValueError("Select the staging or production channel explicitly.")
    if architecture not in {"arm64", "x86_64"}:
        raise ValueError("Unsupported Linux architecture.")
    if package not in {"branespace", "branespace-rd"}:
        raise ValueError("Only Branespace application packages are eligible.")
    if channel == "production" and package == "branespace-rd":
        raise ValueError("R&D packages cannot use the production channel.")
    if apt_distributions:
        from tools.web_shell.package_apt.build import APT_DISTRIBUTIONS

        if (
            channel != "production"
            or any(distro not in APT_DISTRIBUTIONS for distro in apt_distributions)
            or len(set(apt_distributions)) != len(apt_distributions)
        ):
            raise ValueError("Select distinct supported APT distributions for the production feed.")
    if dnf_distributions:
        from branespace.app.runtime.inspection import linux_update_distribution

        if (
            channel != "production"
            or any(
                not linux_update_distribution.supports("dnf", distro, architecture)
                for distro in dnf_distributions
            )
            or len(set(dnf_distributions)) != len(dnf_distributions)
        ):
            raise ValueError("Select distinct supported enterprise DNF distributions for this CPU.")
    if generic_feeds is None:
        # The original unscoped installer selects both portable feeds.
        generic_feeds = () if apt_distributions or dnf_distributions else ("apt", "dnf5")
    elif (
        channel != "production"
        or any(feed not in ("apt", "dnf5") for feed in generic_feeds)
        or len(set(generic_feeds)) != len(generic_feeds)
        or ("apt" in generic_feeds and apt_distributions)
        or not (generic_feeds or apt_distributions or dnf_distributions)
    ):
        raise ValueError("Select distinct published native feeds for this production installer.")
    if not re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", fingerprint):
        raise ValueError("A complete uppercase OpenPGP fingerprint is required.")
    parts = urlsplit(base_url)
    if (
        base_url != parts.geturl()
        or parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[a-z0-9.-]+", parts.netloc)
        or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*", parts.path)
    ):
        raise ValueError("Use a canonical HTTPS repository base without credentials or redirects.")
    for value, pattern in (
        (release_version, r"[0-9][A-Za-z0-9.+_-]{0,79}"),
        (deb_version, r"[0-9][A-Za-z0-9.+:~_-]{0,79}"),
        (rpm_version, r"[0-9][A-Za-z0-9.+~^_]{0,79}"),
        (rpm_release, r"[0-9][A-Za-z0-9.+~^_]{0,79}"),
    ):
        if not re.fullmatch(pattern, value):
            raise ValueError("Explicit safe release and native package versions are required.")
    pins = {
        "CHANNEL": channel,
        "BASE_URL": f"{base_url}/{channel}",
        "REPOSITORY_HOST": parts.hostname,
        "KEY_FINGERPRINT": fingerprint,
        "ARCHITECTURE": architecture,
        "APT_DISTRIBUTIONS": " ".join(sorted(apt_distributions)),
        "DNF_DISTRIBUTIONS": " ".join(sorted(dnf_distributions)),
        "GENERIC_FEEDS": " ".join(sorted(generic_feeds)),
        "RELEASE_VERSION": release_version,
        "DEB_VERSION": deb_version,
        "RPM_VERSION": rpm_version,
        "RPM_RELEASE": rpm_release,
        "PACKAGE": package,
    }
    block = "\n".join(f"    readonly {key}={shlex.quote(value)}" for key, value in pins.items())
    return (
        Path(__file__)
        .with_name("install_linux.sh")
        .read_text()
        .replace("    # RELEASE_PINS", block)
        .replace("APT_OS_RELEASE_PARSER", shlex.quote(OS_RELEASE_AWK))
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "channel",
        "base-url",
        "fingerprint",
        "architecture",
        "release-version",
        "deb-version",
        "rpm-version",
        "rpm-release",
    ):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--package", default="branespace")
    parser.add_argument("--apt-distribution", dest="apt_distributions", action="append", default=[])
    parser.add_argument("--dnf-distribution", dest="dnf_distributions", action="append", default=[])
    parser.add_argument(
        "--generic-feed", dest="generic_feeds", choices=("apt", "dnf5"), action="append"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = vars(parser.parse_args())
    output = args.pop("output")
    script = render_installer(**args)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(script)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
