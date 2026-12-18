"""Disposable Linux launcher binaries, guarded applications and child lifetimes."""

import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from tools.web_shell.linux.launcher import install_launcher


def build_launcher(case, prefix, directory):
    root = Path(case.enterClassContext(tempfile.TemporaryDirectory(prefix=prefix))).resolve()
    app = root / directory
    app.mkdir(mode=0o700)
    install_launcher(app, workspace=root)
    return root, app / "bin/branespace"


def write_guard_application(app, binary, desktop_source):
    binaries = app / "bin"
    binaries.mkdir(parents=True)
    for name in ("branespace", "branespace-desktop"):
        entry = binaries / name
        shutil.copyfile(binary, entry)
        entry.chmod(0o700)
    python = app / "runtime/bin/python3.14"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\nprintf "RUNTIME\\n"\nexec /bin/cat\n')
    python.chmod(0o700)
    desktop = app / "desktop/desktop_ui.py"
    desktop.parent.mkdir()
    desktop.write_text(desktop_source)
    return binaries


def close_process(process):
    if process.poll() is None:
        process.kill()
    process.communicate(timeout=5)


@contextmanager
def running_entry(entry, *, env, **options):
    process = subprocess.Popen(
        [str(entry)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **options
    )
    try:
        yield process
    finally:
        close_process(process)
