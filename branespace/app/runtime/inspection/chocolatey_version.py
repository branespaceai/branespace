"""Exact Chocolatey coordinates for an application release and package revision."""

import re


def package_version(version: str, revision: int) -> str:
    """Preserve release ordering when a package is rebuilt without changing Core."""
    match = (
        re.fullmatch(
            r"((?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3}))"
            r"(?:(a|b|rc)([1-9][0-9]{0,3}))?",
            version,
        )
        if type(version) is str
        else None
    )
    if match is None or type(revision) is not int or not 1 <= revision <= 9999:
        raise ValueError("An exact application release and package revision are required.")
    base, phase, sequence = match.groups()
    if phase is None:
        return f"{base}.{revision}"
    label = {"a": "alpha", "b": "beta", "rc": "rc"}[phase]
    # Keep the prerelease number and revision in one lexical component. A
    # numeric fourth component here would outrank a later prerelease.
    return f"{base}-{label}{int(sequence):04d}r{revision:04d}"
