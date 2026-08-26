"""Closed Python lock parsing for the Core compliance generator."""

from __future__ import annotations

import re
import tomllib
import unicodedata
from urllib.parse import unquote, urlsplit

from tools.release_legal.model import LockCoordinate, ReleaseLegalError

SERVER_DEPENDENCY_COUNT = 13
DEV_ONLY_DEPENDENCY_COUNT = 11

QUALIFIED_PIP = LockCoordinate(
    name="pip",
    version="26.1.1",
    filename="pip-26.1.1-py3-none-any.whl",
    sha256="99cb1c2899893b075ff56e4ed0af55669a955b49ad7fb8d8603ecdaf4ed653fb",
    url=None,
)

_DIGEST = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.!+_-]{0,127})")


def parse_lock_pair(
    server_contents: bytes,
    dev_contents: bytes,
) -> tuple[tuple[LockCoordinate, ...], tuple[LockCoordinate, ...]]:
    """Return exact runtime and build-only coordinates from the two release locks."""

    server = _parse_lock(server_contents, label="server dependency lock")
    dev = _parse_lock(dev_contents, label="development dependency lock")
    if len(server) != SERVER_DEPENDENCY_COUNT:
        raise ReleaseLegalError("server dependency lock must contain exactly 13 packages")
    by_name = {item.name: item for item in dev}
    if any(by_name.get(item.name) != item for item in server):
        raise ReleaseLegalError("server dependency lock is not an exact subset of the dev lock")
    runtime_names = {item.name for item in server}
    build_only = tuple(item for item in dev if item.name not in runtime_names)
    if len(build_only) != DEV_ONLY_DEPENDENCY_COUNT:
        raise ReleaseLegalError("development lock must add exactly 11 build-only packages")
    if QUALIFIED_PIP.name in by_name:
        raise ReleaseLegalError("qualified pip must remain separate from the development lock")
    return server, tuple(sorted((*build_only, QUALIFIED_PIP), key=lambda item: item.name))


def canonical_distribution_name(value: str) -> str:
    """Return the PEP 503 spelling used as the release inventory key."""

    if type(value) is not str or not value or value != value.strip():
        raise ReleaseLegalError("Python distribution name is invalid")
    canonical = re.sub(r"[-_.]+", "-", value).lower()
    if not canonical or canonical != unicodedata.normalize("NFC", canonical):
        raise ReleaseLegalError("Python distribution name is invalid")
    return canonical


def _parse_lock(contents: bytes, *, label: str) -> tuple[LockCoordinate, ...]:
    try:
        text = contents.decode("utf-8")
        value = tomllib.loads(text)
    except (UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseLegalError(f"{label} is not strict UTF-8 TOML") from exc
    if type(value) is not dict or set(value) != {"lock-version", "created-by", "packages"}:
        raise ReleaseLegalError(f"{label} root is invalid")
    if value["lock-version"] != "1.0" or value["created-by"] != "pip":
        raise ReleaseLegalError(f"{label} format coordinates are invalid")
    packages = value["packages"]
    if type(packages) is not list or not packages:
        raise ReleaseLegalError(f"{label} package inventory is invalid")
    coordinates: dict[str, LockCoordinate] = {}
    filenames: set[str] = set()
    folded_filenames: set[str] = set()
    for package in packages:
        coordinate = _parse_package(package, label=label)
        folded = unicodedata.normalize("NFC", coordinate.filename).casefold()
        if (
            coordinate.name in coordinates
            or coordinate.filename in filenames
            or folded in folded_filenames
        ):
            raise ReleaseLegalError(f"{label} contains duplicate or aliased coordinates")
        coordinates[coordinate.name] = coordinate
        filenames.add(coordinate.filename)
        folded_filenames.add(folded)
    return tuple(sorted(coordinates.values(), key=lambda item: item.name))


def _parse_package(value: object, *, label: str) -> LockCoordinate:
    if type(value) is not dict or set(value) != {"name", "version", "wheels"}:
        raise ReleaseLegalError(f"{label} package entry is invalid")
    name = value["name"]
    version = value["version"]
    wheels = value["wheels"]
    if (
        type(name) is not str
        or canonical_distribution_name(name) != name
        or type(version) is not str
        or _VERSION.fullmatch(version) is None
        or type(wheels) is not list
        or len(wheels) != 1
    ):
        raise ReleaseLegalError(f"{label} package coordinates are invalid")
    wheel = wheels[0]
    if type(wheel) is not dict or set(wheel) != {"name", "url", "hashes"}:
        raise ReleaseLegalError(f"{label} wheel coordinate is invalid")
    filename = wheel["name"]
    url = wheel["url"]
    hashes = wheel["hashes"]
    if (
        type(filename) is not str
        or filename != filename.strip()
        or filename != unicodedata.normalize("NFC", filename)
        or filename != filename.rsplit("/", 1)[-1]
        or "\\" in filename
        or not filename.endswith(".whl")
        or type(hashes) is not dict
        or set(hashes) != {"sha256"}
        or type(hashes["sha256"]) is not str
        or _DIGEST.fullmatch(hashes["sha256"]) is None
    ):
        raise ReleaseLegalError(f"{label} wheel filename or hash is invalid")
    _validate_url(url, filename=filename, label=label)
    return LockCoordinate(
        name=name,
        version=version,
        filename=filename,
        sha256=hashes["sha256"],
        url=url,
    )


def _validate_url(value: object, *, filename: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ReleaseLegalError(f"{label} wheel URL is invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ReleaseLegalError(f"{label} wheel URL is invalid") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname != "files.pythonhosted.org"
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/packages/")
        or unquote(parsed.path) != parsed.path
        or parsed.path.rsplit("/", 1)[-1] != filename
        or parsed.geturl() != value
    ):
        raise ReleaseLegalError(f"{label} wheel URL is not canonical Python package custody")


__all__ = (
    "QUALIFIED_PIP",
    "canonical_distribution_name",
    "parse_lock_pair",
)
