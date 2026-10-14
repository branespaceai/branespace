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
