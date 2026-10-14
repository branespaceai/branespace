import sys
import tempfile
from pathlib import Path

from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home


def prepared(test, *, platform="darwin"):
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    home = ensure_home(root / "instance")
    user = root / "user"
    user.mkdir(mode=0o700)
    metadata = persist_installed_runtime_metadata(
        home,
        InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
    )
    paths = ServicePaths(home, user, platform)
    paths.prepare()
    selection = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=root / "release.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=root / "lock.json",
            shell_archive_path=root / "shell.tar.gz",
            core_wheel_path=root / "core.whl",
            integration_contract_path=root / "contract.md",
            app_home=home,
        ),
        metadata.installation_id,
        Path(sys.executable).absolute(),
    )
    save(paths, selection)
    return paths, selection
