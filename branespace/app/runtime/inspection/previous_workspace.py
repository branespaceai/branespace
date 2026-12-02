"""Read a paired Personal workspace through the original installed macOS Core.

The candidate invokes this fixed file with the previously authenticated, older
interpreter. The caller retains the stopped workspace's storage custody.
"""

import hashlib
import json
import sys
from pathlib import Path

from branespace.app.runtime.desktop.application import app_spec
from branespace.app.runtime.desktop.selection import select
from branespace.app.runtime.storage.selection import (
    BUNDLED_SQLITE_PROVIDER,
    FULL_CORE_PROFILE,
    select_core_storage,
)
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from branespace.bootstrap.storage.maintenance import capture_settled_binding


def observe(resources: Path, home: Path) -> dict:
    before = capture_settled_binding(home)
    if (
        before.provider_id != BUNDLED_SQLITE_PROVIDER
        or before.profile != FULL_CORE_PROFILE
        or before.destination_digest is not None
    ):
        raise ValueError("A local Personal SQLite workspace is required.")
    selected = select(app_spec(resources, home))
    metadata = load_installed_runtime_metadata(home)
    if metadata is None or metadata.installation_id != selected.installation_id:
        raise ValueError("The installed workspace changed.")
    with select_core_storage(home, expected_binding=before) as storage:
        bindings = storage.browser_binding_storage().list_for_installation(selected.installation_id)
        active = sorted(
            item.binding_id
            for item in bindings
            if item.installation_id == selected.installation_id
            and item.shell_origin == metadata.shell_origin
            and item.lifecycle_state == "active"
        )
    if not active:
        raise ValueError("The installed workspace has no active pairing at its saved origin.")
    return {
        "selection": selected.payload(),
        "binding": hashlib.sha256(before.to_bytes()).hexdigest(),
        "origin": metadata.shell_origin,
        "pairings": hashlib.sha256(json.dumps(active).encode()).hexdigest(),
    }


if __name__ == "__main__":
    print(json.dumps(observe(Path(sys.argv[1]), Path(sys.argv[2])), separators=(",", ":")))
