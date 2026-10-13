from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import (
    PLUGIN_INSTALL_COMMAND,
    activate_plugin,
    enable_plugin,
    install_plugin,
    require_plugin_command_allowed,
)
from branespace.app.services.extensions.management.skills.catalog import skill_source_roots
from branespace.app.services.extensions.management.skills.packages import wrap_skill_files
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

_IMPORT_LOCK = threading.RLock()


def install_skill_package(
    *,
    home: Path,
    roots: tuple[Path, ...],
    files: Mapping[str, bytes],
    command_origin: str,
    actor_id: str | None,
    storage_provider,
    plugin_id: str | None = None,
    expected_manifest_digest: str | None = None,
) -> dict[str, str]:
    """Create/copy or update a managed skill plugin, then enable and activate it."""
    if storage_provider is None:
        raise TypeError("Skill installation requires selected storage.")
    require_plugin_command_allowed(PLUGIN_INSTALL_COMMAND, command_origin, actor_id, RuntimeError)
    with _IMPORT_LOCK:
        selected_id = plugin_id or f"local.skills.s{uuid4().hex}"
        # Validate before using the identity in any filesystem path.
        manifest, wrapped = wrap_skill_files(files, plugin_id=selected_id)
        directory = home / "plugins" / selected_id
        source = directory / "plugin.json"
        if source.is_symlink() or directory.is_symlink():
            raise ValueError("Managed plugin path must not be a symbolic link.")
        if source.exists():
            previous = PluginManifest.from_mapping(json.loads(source.read_text(encoding="utf-8")))
            if (
                previous.type != "skill"
                or previous.entrypoints
                or expected_manifest_digest != manifest_contract_digest(previous)
            ):
                raise ValueError("The skill plugin changed; reload it before saving.")
            major, minor, patch = previous.version.split(".")
            manifest["version"] = f"{major}.{minor}.{int(patch) + 1}"
        elif plugin_id is not None or expected_manifest_digest is not None:
            raise ValueError("Only managed skill plugins can be updated; create a local copy.")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Immutable source revision directories keep old staged resources intact.
        revision = f"revisions/{uuid4().hex}"
        for path, content in wrapped.items():
            target = directory / revision / path
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open("xb") as stream:
                os.chmod(target, 0o600)
                stream.write(content)
        manifest["runtime_artifacts"] = [f"{revision}/{path}" for path in wrapped]
        for skill in manifest["skills"]:
            skill["path"] = f"{revision}/{skill['path']}"
        temporary = directory / f".manifest-{uuid4().hex}"
        temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(source)
        arguments = {
            "storage_provider": storage_provider,
            "home": home,
            "plugin_id": selected_id,
            "plugin_source_roots": skill_source_roots(home, roots),
            "command_origin": command_origin,
            "actor_id": actor_id,
        }
        install_plugin(**arguments)
        enable_plugin(**arguments)
        result = activate_plugin(**arguments)
        if not result.activated:
            raise ValueError("The skill plugin was saved but activation failed; inspect Plugins.")
        return {
            "plugin_id": selected_id,
            "version": manifest["version"],
            "manifest_digest": result.manifest_digest,
            "runtime_artifact_revision": result.runtime_artifact_revision,
        }
