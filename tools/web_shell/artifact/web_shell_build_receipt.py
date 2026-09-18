"""Closed canonical contract for a qualified deterministic Web Shell build."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

SCHEMA_ID = "branespace.web_shell_qualified_build_receipt.v1"
PROFILE_ID = "branespace.web_shell.offline_locked_build.v1"
PACKAGE_JSON_PATH = "shell/web/package.json"
PACKAGE_LOCK_PATH = "shell/web/package-lock.json"
MAX_RECEIPT_BYTES = 16 * 1024 * 1024
MAX_TARBALL_RECORDS = 8192
MAX_TARBALL_TOTAL_BYTES = 2 * 1024 * 1024 * 1024

COMMANDS = [
    {
        "argv": [
            "node",
            "npm-cli",
            "ci",
            "--cache",
            ".branespace-npm-cache",
            "--offline",
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
        ],
        "cwd": "shell/web",
        "role": "npm_install",
    },
    {
        "argv": ["node", "node_modules/typescript/bin/tsc", "--noEmit"],
        "cwd": "shell/web",
        "role": "typescript_check",
    },
    {
        "argv": ["node", "node_modules/vite/bin/vite.js", "build"],
        "cwd": "shell/web",
        "role": "vite_build",
    },
]

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_LOCK_PATH = re.compile(
    r"node_modules/(?:@[a-z0-9._-]+/)?[a-z0-9._-]+"
    r"(?:/node_modules/(?:@[a-z0-9._-]+/)?[a-z0-9._-]+)*\Z"
)
_DEPENDENCY_SCOPES = {"build_only", "production", "production_and_build"}


class QualifiedBuildReceiptError(RuntimeError):
    """The qualified-build receipt is noncanonical, incomplete, or inconsistent."""


def canonical_json_bytes(value: object) -> bytes:
    """Return the receipt's deterministic JSON profile with one trailing newline."""

    return (
        json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def validate_qualified_build_receipt_bytes(contents: bytes) -> dict[str, object]:
    """Validate exact canonical bytes and return their closed receipt value."""

    if type(contents) is not bytes or not contents or len(contents) > MAX_RECEIPT_BYTES:
        raise QualifiedBuildReceiptError("Web Shell qualified-build receipt bytes are invalid")
    value = _strict_object(contents)
    if canonical_json_bytes(value) != contents:
        raise QualifiedBuildReceiptError("Web Shell qualified-build receipt is not canonical JSON")
    allowed = {
        "commands",
        "offline_cache",
        "output",
        "profile_id",
        "schema_id",
        "schema_version",
        "source",
        "toolchain",
    }
    if "source_date_epoch" in value:
        allowed.add("source_date_epoch")
    _exact_keys(value, allowed, role="receipt")
    if (
        value["schema_id"] != SCHEMA_ID
        or value["schema_version"] != 1
        or value["profile_id"] != PROFILE_ID
    ):
        raise QualifiedBuildReceiptError("Web Shell qualified-build receipt profile is unsupported")
    if "source_date_epoch" in value:
        epoch = value["source_date_epoch"]
        if type(epoch) is not int or not 0 <= epoch <= 253402300799:
            raise QualifiedBuildReceiptError("Web Shell build SOURCE_DATE_EPOCH is invalid")
    _validate_source(_mapping(value["source"], role="source"))
    if value["commands"] != COMMANDS:
        raise QualifiedBuildReceiptError("Web Shell qualified-build commands differ")
    _validate_toolchain(_mapping(value["toolchain"], role="toolchain"))
    _validate_offline_cache(_mapping(value["offline_cache"], role="offline cache"))
    _validate_output(_mapping(value["output"], role="output"))
    return value


def tarball_inventory_sha256(records: list[object]) -> str:
    """Return the exact digest profile used by offline_cache.inventory_sha256."""

    return _sha256(canonical_json_bytes(records))


def _validate_source(source: dict[str, object]) -> None:
    _exact_keys(
        source,
        {"commit", "package_json", "package_lock", "repository_id", "root"},
        role="source",
    )
    if (
        source["repository_id"] != "branespace"
        or source["root"] != "shell/web"
        or type(source["commit"]) is not str
        or _COMMIT.fullmatch(source["commit"]) is None
    ):
        raise QualifiedBuildReceiptError("Web Shell qualified-build source is invalid")
    _validate_file_record(
        _mapping(source["package_json"], role="source package.json"),
        expected_path=PACKAGE_JSON_PATH,
        role="source package.json",
    )
    _validate_file_record(
        _mapping(source["package_lock"], role="source package lock"),
        expected_path=PACKAGE_LOCK_PATH,
        role="source package lock",
    )


def _validate_toolchain(toolchain: dict[str, object]) -> None:
    _exact_keys(
        toolchain,
        {
            "architecture",
            "installed_lock_closure_protocol",
            "installed_lock_closure_tree_sha256",
            "node",
            "npm",
            "platform",
            "typescript",
            "vite",
            "vite_plugin_solid",
        },
        role="toolchain",
    )
    _safe_string(toolchain["platform"], role="toolchain platform")
    _safe_string(toolchain["architecture"], role="toolchain architecture")
    if (
        toolchain["installed_lock_closure_protocol"]
        != "branespace.npm_installed_lock_package_trees.v1"
    ):
        raise QualifiedBuildReceiptError("Web Shell installed-closure protocol is unsupported")
    _digest(toolchain["installed_lock_closure_tree_sha256"], role="installed closure")

    node = _mapping(toolchain["node"], role="Node coordinate")
    _exact_keys(
        node,
        {
            "distribution_tree_sha256",
            "executable_sha256",
            "implementation",
            "version",
            "version_output_sha256",
        },
        role="Node coordinate",
    )
    if node["implementation"] != "node":
        raise QualifiedBuildReceiptError("Web Shell Node implementation is invalid")
    _safe_string(node["version"], role="Node version")
    _digest(node["distribution_tree_sha256"], role="Node distribution tree")
    _digest(node["executable_sha256"], role="Node executable")
    _digest(node["version_output_sha256"], role="Node version output")

    npm = _mapping(toolchain["npm"], role="npm coordinate")
    _exact_keys(
        npm,
        {
            "cli_path",
            "cli_sha256",
            "implementation",
            "package_tree_sha256",
            "version",
            "version_output_sha256",
        },
        role="npm coordinate",
    )
    if npm["implementation"] != "npm" or npm["cli_path"] != "bin/npm-cli.js":
        raise QualifiedBuildReceiptError("Web Shell npm implementation is invalid")
    _safe_string(npm["version"], role="npm version")
    for field in ("cli_sha256", "package_tree_sha256", "version_output_sha256"):
        _digest(npm[field], role=f"npm {field}")

    _validate_package_tool(
        _mapping(toolchain["typescript"], role="TypeScript coordinate"),
        role="TypeScript",
        entrypoint="node_modules/typescript/bin/tsc",
    )
    _validate_package_tool(
        _mapping(toolchain["vite"], role="Vite coordinate"),
        role="Vite",
        entrypoint="node_modules/vite/bin/vite.js",
    )
    plugin = _mapping(toolchain["vite_plugin_solid"], role="Vite Solid plugin coordinate")
    _exact_keys(
        plugin,
        {"lock_integrity", "package_tree_sha256", "version"},
        role="Vite Solid plugin coordinate",
    )
    _safe_string(plugin["version"], role="Vite Solid plugin version")
    _integrity(plugin["lock_integrity"], role="Vite Solid plugin integrity")
    _digest(plugin["package_tree_sha256"], role="Vite Solid plugin tree")


def _validate_package_tool(
    tool: dict[str, object],
    *,
    role: str,
    entrypoint: str,
) -> None:
    _exact_keys(
        tool,
        {
            "entrypoint_path",
            "entrypoint_sha256",
            "lock_integrity",
            "package_tree_sha256",
            "version",
        },
        role=f"{role} coordinate",
    )
    if tool["entrypoint_path"] != entrypoint:
        raise QualifiedBuildReceiptError(f"Web Shell {role} entrypoint is invalid")
    _safe_string(tool["version"], role=f"{role} version")
    _integrity(tool["lock_integrity"], role=f"{role} integrity")
    _digest(tool["entrypoint_sha256"], role=f"{role} entrypoint")
    _digest(tool["package_tree_sha256"], role=f"{role} package tree")


def _validate_offline_cache(cache: dict[str, object]) -> None:
    _exact_keys(
        cache,
        {"inventory_sha256", "protocol", "records", "tarball_count", "total_size"},
        role="offline cache",
    )
    if cache["protocol"] != "branespace.npm_cache_tarball_inventory.v1":
        raise QualifiedBuildReceiptError("Web Shell offline-cache protocol is unsupported")
    records = cache["records"]
    if type(records) is not list or not 1 <= len(records) <= MAX_TARBALL_RECORDS:
        raise QualifiedBuildReceiptError("Web Shell offline-cache records are invalid")
    paths: list[str] = []
    total = 0
    for raw in records:
        record = _mapping(raw, role="offline-cache record")
        _exact_keys(
            record,
            {
                "integrity",
                "lock_path",
                "name",
                "resolved",
                "scope",
                "sha256",
                "size",
                "version",
            },
            role="offline-cache record",
        )
        lock_path = _safe_string(record["lock_path"], role="offline-cache lock path")
        if _LOCK_PATH.fullmatch(lock_path) is None:
            raise QualifiedBuildReceiptError("Web Shell offline-cache lock path is invalid")
        paths.append(lock_path)
        _safe_string(record["name"], role="offline-cache package name")
        _safe_string(record["version"], role="offline-cache package version")
        if record["scope"] not in _DEPENDENCY_SCOPES:
            raise QualifiedBuildReceiptError("Web Shell offline-cache scope is invalid")
        _registry_url(record["resolved"])
        _integrity(record["integrity"], role="offline-cache integrity")
        _digest(record["sha256"], role="offline-cache tarball")
        size = record["size"]
        if type(size) is not int or not 1 <= size <= MAX_TARBALL_TOTAL_BYTES:
            raise QualifiedBuildReceiptError("Web Shell offline-cache tarball size is invalid")
        total += size
    if paths != sorted(set(paths)):
        raise QualifiedBuildReceiptError("Web Shell offline-cache records are not ordered")
    if (
        cache["tarball_count"] != len(records)
        or cache["total_size"] != total
        or total > MAX_TARBALL_TOTAL_BYTES
        or cache["inventory_sha256"] != tarball_inventory_sha256(records)
    ):
        raise QualifiedBuildReceiptError("Web Shell offline-cache summary is invalid")


def _validate_output(output: dict[str, object]) -> None:
    _exact_keys(
        output,
        {"files_count", "protocol", "root", "total_size", "tree_sha256"},
        role="output",
    )
    if output["root"] != "dist" or output["protocol"] != "branespace.regular_file_tree.v1":
        raise QualifiedBuildReceiptError("Web Shell qualified-build output root is invalid")
    files = output["files_count"]
    total = output["total_size"]
    if type(files) is not int or not 1 <= files <= 8192:
        raise QualifiedBuildReceiptError("Web Shell qualified-build output count is invalid")
    if type(total) is not int or not 1 <= total <= 384 * 1024 * 1024:
        raise QualifiedBuildReceiptError("Web Shell qualified-build output size is invalid")
    _digest(output["tree_sha256"], role="qualified-build output tree")


def _validate_file_record(
    record: dict[str, object],
    *,
    expected_path: str,
    role: str,
) -> None:
    _exact_keys(record, {"path", "sha256", "size"}, role=role)
    if record["path"] != expected_path:
        raise QualifiedBuildReceiptError(f"Web Shell {role} path is invalid")
    _digest(record["sha256"], role=f"{role} digest")
    size = record["size"]
    if type(size) is not int or not 1 <= size <= 16 * 1024 * 1024:
        raise QualifiedBuildReceiptError(f"Web Shell {role} size is invalid")


def _strict_object(contents: bytes) -> dict[str, object]:
    def pairs(values: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in values:
            if key in result:
                raise QualifiedBuildReceiptError(
                    "Web Shell qualified-build receipt has a duplicate JSON key"
                )
            result[key] = value
        return result

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(
                QualifiedBuildReceiptError(f"invalid receipt number: {value}")
            ),
            parse_float=lambda value: (_ for _ in ()).throw(
                QualifiedBuildReceiptError(f"unsupported receipt float: {value}")
            ),
        )
    except (RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise QualifiedBuildReceiptError(
            "Web Shell qualified-build receipt is not strict JSON"
        ) from exc
    if type(value) is not dict:
        raise QualifiedBuildReceiptError("Web Shell qualified-build receipt must be an object")
    return value


def _mapping(value: object, *, role: str) -> dict[str, object]:
    if type(value) is not dict:
        raise QualifiedBuildReceiptError(f"Web Shell {role} must be an object")
    return value


def _exact_keys(value: Mapping[str, object], expected: set[str], *, role: str) -> None:
    if set(value) != expected:
        raise QualifiedBuildReceiptError(f"Web Shell {role} has unknown or missing fields")


def _safe_string(value: object, *, role: str) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 2048
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise QualifiedBuildReceiptError(f"Web Shell {role} is invalid")
    return value


def _digest(value: object, *, role: str) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise QualifiedBuildReceiptError(f"Web Shell {role} digest is invalid")
    return value


def _integrity(value: object, *, role: str) -> str:
    text = _safe_string(value, role=role)
    if not text.startswith("sha512-"):
        raise QualifiedBuildReceiptError(f"Web Shell {role} is not SHA-512")
    try:
        raw = base64.b64decode(text[7:], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise QualifiedBuildReceiptError(f"Web Shell {role} is not canonical base64") from exc
    if len(raw) != 64 or base64.b64encode(raw).decode("ascii") != text[7:]:
        raise QualifiedBuildReceiptError(f"Web Shell {role} is not exact SHA-512")
    return text


def _registry_url(value: object) -> str:
    url = _safe_string(value, role="offline-cache resolved URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "registry.npmjs.org"
        or not parsed.path.startswith("/")
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
    ):
        raise QualifiedBuildReceiptError("Web Shell offline-cache registry URL is invalid")
    return url


def _sha256(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"
