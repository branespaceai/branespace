"""Optional publisher prose and preview declarations, read as inert data.

They introduce no executable identity or authority. Existing manifest, declared
runtime-resource and signed-package integrity rules still cover any included bytes.
"""

from __future__ import annotations

import json
import os
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys

from .artifact_filesystem import (
    PluginRuntimeArtifactError,
    _open_directory_chain,
    _read_stable_regular_file,
)

PLUGIN_PREVIEW_MAX_BYTES = 524_288
_SIDECAR_FIELDS = frozenset({"schema_version", "plugin_id", "summary", "description"})
_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"{port}{number}" for port in ("COM", "LPT") for number in range(1, 10)}
)
_PREVIEW_UNAVAILABLE = "plugin preview is unavailable."


@dataclass(frozen=True)
class PluginCatalogPreview:
    """A canonical path inside the plugin folder and the image's alternative text."""

    path: str
    alt: str


@dataclass(frozen=True)
class PluginCatalog:
    summary: str
    description: str
    preview: PluginCatalogPreview | None


def read_plugin_catalog_metadata(manifest_path: str | Path, plugin_id: str) -> dict[str, str]:
    """Return only the prose; Registry development preparation relies on this shape."""
    catalog = read_plugin_catalog(manifest_path, plugin_id)
    if catalog is None:
        return {}
    return {"summary": catalog.summary, "description": catalog.description}


def read_plugin_catalog(manifest_path: str | Path, plugin_id: str) -> PluginCatalog | None:
    """Missing or invalid documentation cannot block lifecycle inspection.

    The caller supplies an already discovered manifest. A source may keep its
    prose in its existing registry directory instead. Never follow a sidecar
    symlink or block on a pipe/device, and never include arbitrary files.
    Version 2 may declare a preview; reading the declaration never opens it.
    """
    if not _has_native_flags():
        return None
    try:
        parent = os.open(Path(manifest_path).parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                descriptor = os.open("catalog.json", flags, dir_fd=parent)
            except FileNotFoundError:
                registry = os.open(
                    "registry", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                )
                try:
                    descriptor = os.open("catalog.json", flags, dir_fd=registry)
                finally:
                    os.close(registry)
        finally:
            os.close(parent)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                return None
            raw = source.read(8193)
        if len(raw) > 8192:
            return None
        # Duplicate keys at any depth, or unknown top-level keys, reject the whole sidecar.
        value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if not isinstance(value, dict) or type(value.get("schema_version")) is not int:
            return None
        version = value["schema_version"]
        allowed = _SIDECAR_FIELDS | {"preview"} if version == 2 else _SIDECAR_FIELDS
        if version not in (1, 2) or not _SIDECAR_FIELDS <= set(value) <= allowed:
            return None
        if value["plugin_id"] != plugin_id:
            return None
        for field, bound in (("summary", 512), ("description", 4096)):
            text = value[field]
            if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > bound:
                return None
            if any(ord(char) < 32 and char not in "\n\t" for char in text):
                return None
        return PluginCatalog(
            summary=value["summary"].strip(),
            description=value["description"].strip(),
            preview=_catalog_preview(value.get("preview")),
        )
    except OSError, ValueError, UnicodeError, RecursionError, NotImplementedError:
        return None


def read_plugin_catalog_preview(
    manifest_path: str | Path, preview: PluginCatalogPreview
) -> bytes | None:
    """Read one declared preview of at most PLUGIN_PREVIEW_MAX_BYTES without following links.

    Each component below the plugin folder is opened relative to its parent and
    verified again afterwards. A missing primitive or any change leaves no preview.
    """
    components = _preview_components(preview.path)
    if components is None or not _has_native_flags():
        return None
    try:
        root = os.open(Path(manifest_path).parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with _open_directory_chain(
                root_descriptor=root,
                components=components[:-1],
                error_type=PluginRuntimeArtifactError,
                message=_PREVIEW_UNAVAILABLE,
            ) as parent:
                content, _ = _read_stable_regular_file(
                    parent_descriptor=parent,
                    name=components[-1],
                    error_type=PluginRuntimeArtifactError,
                    message=_PREVIEW_UNAVAILABLE,
                    require_stage_mode=False,
                    maximum_operation_bytes=PLUGIN_PREVIEW_MAX_BYTES,
                    operation_limit_message=_PREVIEW_UNAVAILABLE,
                )
        finally:
            os.close(root)
    except OSError, PluginRuntimeArtifactError, NotImplementedError, ValueError:
        return None
    return content


def _catalog_preview(value: object) -> PluginCatalogPreview | None:
    """A malformed declaration, including unknown keys, invalidates only the preview."""
    if not isinstance(value, dict) or set(value) != {"path", "alt"}:
        return None
    path, alt = value["path"], value["alt"]
    if not isinstance(path, str) or _preview_components(path) is None:
        return None
    if not isinstance(alt, str) or not alt.strip() or not _plain_text(alt, 256):
        return None
    return PluginCatalogPreview(path=path, alt=alt.strip())


def _preview_components(path: str) -> tuple[str, ...] | None:
    """Accept only canonical relative paths that mean the same on every platform."""
    if not _plain_text(path, 240) or not path or unicodedata.normalize("NFC", path) != path:
        return None
    components = tuple(path.split("/"))
    if len(components) > 8:
        return None
    for component in components:
        if (
            component in {"", ".", ".."}
            or component[-1] in ". "
            or any(char in "\\:" for char in component)
            or component.split(".", 1)[0].upper() in _DEVICE_NAMES
        ):
            return None
    return components


def _plain_text(text: str, bound: int) -> bool:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        return False
    return size <= bound and not any(unicodedata.category(char) == "Cc" for char in text)


def _has_native_flags() -> bool:
    return all(
        type(getattr(os, name, None)) is int and getattr(os, name) != 0
        for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")
    )
