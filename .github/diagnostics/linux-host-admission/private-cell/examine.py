"""Observe real provider registration and ordinary local identity without invoking a command."""
import argparse
import hashlib
import inspect
import json
import os
import platform
import sys
import sysconfig
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('source', type=Path)
parser.add_argument('expect', choices=('admit', 'refuse', 'observe'))
parser.add_argument('--historical-september', action='store_true')
args = parser.parse_args()
if (os.getuid() == 0 or os.geteuid() == 0 or os.getresuid() != (os.getuid(),) * 3
        or os.getresgid() != (os.getgid(),) * 3):
    raise SystemExit('ordinary non-root principal required')
source = args.source.resolve()
from branespace.app.runtime.computer.host import resolve_local_computer_host_facts
actual_install = Path(inspect.getfile(resolve_local_computer_host_facts)).resolve()
assert actual_install.is_relative_to(Path(sysconfig.get_path('purelib')).resolve())
sys.path[:0] = [str(source / 'plugins/provider.computer.local_linux'), str(source / 'tests/linux')]
from branespace_computer_local_linux import runtime
from test_runtime import Registration
identity = runtime._observe_interpreter_identity()
manifest = json.loads((source / 'plugins/provider.computer.local_linux/plugin.json').read_text())
registry = Registration()
refusal = None
try:
    runtime.register(registry)
except runtime.LocalLinuxProviderUnavailableError as exc:
    refusal = type(exc).__name__
with open('/proc/self/exe', 'rb') as current:
    binary = hashlib.file_digest(current, 'sha256').hexdigest()
if args.historical_september:
    known = os.uname()
    assert list(known)[2:] == ['7.0.14-linuxkit', '#1 SMP PREEMPT Sun Sep 20 16:14:09 UTC 2026', 'aarch64']
    info = platform.freedesktop_os_release()
    assert (info['ID'], info['VERSION_ID']) == ('debian','13')
    assert binary == '8f054f13aeac907126ad34d8f0068e9b952686399f19d7d62e634bf6b28ada9d'
else:
    assert binary == {'aarch64':'0e473f6ddc7f9a99b4197c8c051452f6c483f96f18e847e674378048b580c42d', 'x86_64':'1fd534136499c05c3031d9453d279b257e225072341c68a1d0c4b30b96dc5d17'}[os.uname().machine]
status = Path('/proc/thread-self/status').read_text().splitlines()
cap = {x.split(':',1)[0]:int(x.split(':',1)[1].strip(),16) for x in status if x.startswith(('CapInh:', 'CapPrm:', 'CapEff:', 'CapAmb:'))}
assert len(cap)==4 and not any(cap.values())
profile = platform.freedesktop_os_release()
k = os.uname()
callbacks = [name for name, _ in registry.calls]
passed = (refusal is None and callbacks == ['provider','resolver','contract']) if args.expect=='admit' else (refusal is not None and not callbacks) if args.expect=='refuse' else (refusal is not None and not callbacks) or (refusal is None and callbacks==['provider','resolver','contract'])
print('LINUX_REGISTER='+json.dumps({'expected':args.expect,'matched':passed,'provider_version':manifest['version'],'distro':{key:profile.get(key) for key in ('ID','VERSION_ID','PRETTY_NAME')},'kernel':[k.sysname,k.release,k.version,k.machine],'python_abi':identity[3],'python':list(identity[1]),'python_sha256':binary,'ordinary_uid':os.getuid(),'equal_uids':True,'active_credentials_zero':True,'calls':callbacks,'refusal':refusal,'computer_commands':0},sort_keys=True), flush=True)
if not passed: raise SystemExit(1)
