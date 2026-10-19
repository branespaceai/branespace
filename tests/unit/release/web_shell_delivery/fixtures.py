"""Inert coordinates and OS-command fixtures; never used by a real installer."""

import hashlib
import json

from tests.unit.release.web_shell_distribution.web_shell_fixtures import support_profile


def coordinates(version="0.1.0rc1", architecture="arm64", os_version="27.0.1", *, bounded=False):
    lock = {
        "release": {"version": version},
        "qualified_host": {
            "architecture": architecture,
            "operating_system": "macos",
            "operating_system_version": os_version,
        },
    }
    if bounded:
        lock["qualified_host"].update(python_implementation="CPython", python_version="3.14.5")
    lock_bytes = json.dumps(lock).encode()
    record = {
        "schema_id": "branespace.web_shell_compatibility.v1",
        "schema_version": 1,
        "core": {"compatibility_lock_sha256": "sha256:" + hashlib.sha256(lock_bytes).hexdigest()},
        "envelope": {
            "operating_system": {
                "name": "macos",
                "architecture": architecture,
                "version": os_version,
            }
        },
    }
    if bounded:
        profile = support_profile()
        profile["architecture"] = architecture
        profile["operating_system"]["versions"] = {"minimum": "27.0", "maximum_exclusive": "28.0"}
        record["schema_id"] = "branespace.web_shell_compatibility.v2"
        record["schema_version"] = 2
        record["envelope"].update(
            support_profile=profile,
            runtime={
                "implementation": "cpython",
                "version": "3.14.5",
                "architecture": architecture,
                "platform": "darwin",
            },
            browser={"name": "safari", "version": "26.5.2"},
        )
    record_bytes = json.dumps(record).encode()
    return record_bytes, lock_bytes, "sha256:" + hashlib.sha256(record_bytes).hexdigest()


COMMAND_FIXTURE = r"""
import json, os, pathlib, shutil, sys, tempfile
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
state = json.loads(pathlib.Path(os.environ['DELIVERY_FIXTURE']).read_text())
with open(state['journal'], 'a') as log:
    log.write(json.dumps([name, *args]) + '\n')
if name == 'uname': print('Darwin' if args == ['-s'] else state.get('machine', 'arm64'))
elif name == 'id': print(state.get('uid', 501))
elif name == 'sysctl': print(state.get('arm64', 1))
elif name == 'sw_vers': print(state.get('os_version', '27.0.1'))
elif name == 'stat': print(pathlib.Path(args[-1]).stat().st_size)
elif name == 'mktemp':
    print(tempfile.mkdtemp(prefix='installer-', dir=state['root']))
elif name == 'curl':
    if state.get('download_error'): sys.exit(18)
    shutil.copyfile(state['image'], args[args.index('--output') + 1])
    print(state.get('http_status', '200'), end='')
elif name == 'codesign':
    stage = 'app_signature' if args[-1].endswith('.app') else 'image_signature'
    if state.get(stage) == 'reject': sys.exit(1)
elif name == 'spctl':
    if args == ['--status']:
        print(state.get('policy', 'assessments enabled'))
    else:
        if state.get('assessment_error'): sys.exit(1)
        print(json.dumps({'assessment:verdict': state.get('verdict', True),
            'assessment:authority': {'assessment:authority:source': state.get('authority', 'Notarized Developer ID')}}))
elif name == 'hdiutil':
    if args[0] == 'detach':
        sys.exit(1 if state.get('detach_error') else 0)
    if state.get('attach_error'): sys.exit(1)
    mount = pathlib.Path(args[args.index('-mountpoint') + 1])
    if state.get('missing_app'): sys.exit(0)
    app = mount / 'Branespace.app'
    resources = app / 'Contents/Resources/release'
    resources.mkdir(parents=True)
    (app / 'Contents/Info.plist').write_text(json.dumps(state['plist']))
    (resources / 'shell-compatibility.json').write_text(state['record'] + (' ' if state.get('changed_record') else ''))
elif name == 'plutil':
    value = json.loads(pathlib.Path(args[-1]).read_text())
    for part in args[args.index('-extract') + 1].split('.'): value = value[part]
    if '-expect' in args and not isinstance(value, str): sys.exit(1)
    print(str(value).lower() if isinstance(value, bool) else value)
elif name == 'open':
    pathlib.Path(state['opened']).write_text('opened')
    if state.get('open_error'): sys.exit(1)
else: raise AssertionError(name)
"""


def native_resume_fixture(root_path, real_python):
    """Synthetic release authentication around real native exec/Core/Shell.

    This substitutes only installed-package coordinates and the user-home lookup.
    It is never included in an application or called by an installer.
    """
    import base64
    import os
    import sys
    from pathlib import Path
    from unittest.mock import Mock, patch

    from branespace.app.runtime.custody import native_resume
    from branespace.app.runtime.desktop.selection import ServicePaths
    from branespace.app.runtime.web_shell import processes, supervisor
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease

    args = sys.argv[1:]
    prefix = ["-I", "-B", "-m", "branespace.app.runtime.custody.native_resume"]
    if args[:4] != prefix:
        os.execv(real_python, [real_python, *args])  # The packaged Shell bootstrap.
    root = Path(root_path)
    settings = json.loads((root / "fixture-release.json").read_text())
    release = VerifiedWebShellRelease(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        {key: base64.b64decode(value) for key, value in settings["payloads"].items()},
        settings["manifest"],
        "0.1.0rc1",
    )
    source = Path(__file__).resolve().parents[4]
    spawn = processes._popen
    resume = native_resume.resume

    def observed_resume(raw):
        try:
            return resume(raw)
        except Exception:
            import traceback

            traceback.print_exc(limit=6)
            raise

    def from_source(command, **kwargs):
        if "--core-child" in command:
            command = [
                real_python,
                "-I",
                "-B",
                "-c",
                f"import sys;sys.path.insert(0,{str(source)!r});"
                "from branespace.app.runtime.web_shell.core_child import _core_child_main;"
                "sys.exit(_core_child_main(sys.argv[1:]))",
                *command[command.index("--core-child") + 1 :],
            ]
        return spawn(command, **kwargs)

    (root / "resume-process.json").write_text(json.dumps({"pid": os.getpid(), "args": args[:4]}))
    sys.executable = settings["interpreter"]
    sys.argv = [prefix[-1], *args[4:]]
    with (
        patch.object(
            native_resume, "paths_for", return_value=ServicePaths(root / "home", root / "user")
        ),
        patch.object(supervisor, "verify_web_shell_release", return_value=release),
        patch.object(processes, "_popen", side_effect=from_source),
        patch.object(native_resume, "resume", side_effect=observed_resume),
    ):
        raise SystemExit(native_resume.main())
