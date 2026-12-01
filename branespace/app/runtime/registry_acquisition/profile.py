"""Closed application wire profile; no downloaded value is effect authority."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from urllib.parse import urlsplit

PROFILE = "branespace.registry.package.v1"
COMMUNITY_PROFILE = "branespace.registry.package.v2"
MAX_PACKAGE = 64 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_RELEASE = 1024 * 1024
MAX_FILES = 4096
METADATA_LIMITS = {"root": 65536, "timestamp": 16384, "snapshot": 262144, "targets": 8388608}
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")


class AcquisitionRejected(ValueError):
    """Content-free rejection suitable for the trusted local command surface."""


class RegistryInstallSourceConflict(AcquisitionRejected):
    """The selected plugin is already owned by a local installation source."""

    def __init__(self) -> None:
        super().__init__(
            "This plugin is already installed from a local source. Use that source to update it."
        )


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise AcquisitionRejected("Invalid package digest.")
    return value


def token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value) or value in {".", ".."}:
        raise AcquisitionRejected("Invalid release coordinate.")
    return value


def path(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 240
        or unicodedata.normalize("NFC", value) != value
        or len(value.split("/")) > 16
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or any(ord(char) < 32 or ord(char) == 127 or char in "\\:" for char in value)
    ):
        raise AcquisitionRejected("Invalid package path.")
    return value


def closed(value, names):
    if not isinstance(value, Mapping) or set(value) != set(names.split()):
        raise AcquisitionRejected("Invalid package document shape.")
    return value


def integer(value, maximum, minimum=0):
    if type(value) is not int or not minimum <= value <= maximum:
        raise AcquisitionRejected("Invalid package size or count.")
    return value


def _pairs(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise AcquisitionRejected("Duplicate document key.")
        result[name] = value
    return result


def _reject_number(_):
    raise AcquisitionRejected("Non-integer document number.")


def decode(raw: bytes, maximum=MAX_RELEASE):
    if type(raw) is not bytes or len(raw) > maximum:
        raise AcquisitionRejected("Package document is too large.")
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_float=_reject_number,
            parse_constant=_reject_number,
        )
    except ValueError, UnicodeError, RecursionError:
        raise AcquisitionRejected("Invalid package document.") from None


def encode(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def release_document(raw, *, registry_id, plugin_id, version):
    value = closed(
        decode(raw),
        "schemaVersion profile registryId pluginId version name "
        "manifestSha256 package source license compatibility files",
    )
    if encode(value) != raw:
        raise AcquisitionRejected("Release document is not canonically encoded.")
    if (
        type(value["schemaVersion"]) is not int
        or value["schemaVersion"] != 1
        or value["profile"] not in (PROFILE, COMMUNITY_PROFILE)
        or value["registryId"] != registry_id
        or value["pluginId"] != token(plugin_id)
        or value["version"] != token(version)
    ):
        raise AcquisitionRejected("Release identity disagrees with the requested coordinate.")
    if not isinstance(value["name"], str) or not 1 <= len(value["name"]) <= 256:
        raise AcquisitionRejected("Invalid release name.")
    sha(value["manifestSha256"])
    package = closed(value["package"], "target sha256 sizeBytes")
    if package["target"] != f"packages/{sha(package['sha256'])}.bspkg":
        raise AcquisitionRejected("Package target is not content addressed.")
    integer(package["sizeBytes"], MAX_PACKAGE, 1)
    source = closed(value["source"], "repository commit subpath")
    try:
        repository = urlsplit(source["repository"])
        valid_repository = (
            repository.scheme == "https"
            and repository.hostname
            and not repository.username
            and not repository.password
            and not repository.query
            and not repository.fragment
        )
    except ValueError, TypeError:
        valid_repository = False
    if (
        not valid_repository
        or not isinstance(source["commit"], str)
        or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", source["commit"])
    ):
        raise AcquisitionRejected("Release source is not an immutable HTTPS Git coordinate.")
    path(source["subpath"])
    license_id = value["license"]
    if value["profile"] == PROFILE:
        if license_id != "AGPL-3.0-only":
            raise AcquisitionRejected("Unsupported first-party package license.")
    elif (
        not isinstance(license_id, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,127}", license_id)
        or license_id.startswith("LicenseRef-")
    ):
        raise AcquisitionRejected("Invalid community package license identifier.")
    compatibility = closed(value["compatibility"], "python coreVersion platforms architectures")
    if compatibility["python"] != "3.14":
        raise AcquisitionRejected("Unsupported package Python profile.")
    token(compatibility["coreVersion"])
    for name, allowed in (
        ("platforms", {"darwin", "linux", "win32"}),
        ("architectures", {"arm64", "x86_64"}),
    ):
        items = compatibility[name]
        if (
            not isinstance(items, list)
            or not items
            or any(not isinstance(item, str) for item in items)
            or len(items) != len(set(items))
            or not set(items) <= allowed
        ):
            raise AcquisitionRejected("Invalid package compatibility profile.")
    files = value["files"]
    if not isinstance(files, list) or not 2 <= len(files) <= MAX_FILES:
        raise AcquisitionRejected("Invalid package inventory.")
    names = []
    for item in files:
        closed(item, "path sha256 sizeBytes")
        names.append(path(item["path"]))
        sha(item["sha256"])
        integer(item["sizeBytes"], MAX_FILE)
    folded = [name.casefold() for name in names]
    if names != sorted(names) or len(set(folded)) != len(names):
        raise AcquisitionRejected("Package inventory contains conflicting or unordered paths.")
    for name in folded:
        if any(parent in folded for parent in _parents(name)):
            raise AcquisitionRejected("Package inventory has a file/directory conflict.")
    if not {"plugin.json", "LICENSE"} <= set(names):
        raise AcquisitionRejected("Package lacks its manifest or license text.")
    return value


def _parents(name):
    parts = name.split("/")
    return ("/".join(parts[:i]) for i in range(1, len(parts)))
