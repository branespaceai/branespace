"""Execute the untouched committed Linux native tests under an installed Core."""
import inspect
import json
import os
import sys
import sysconfig
import unittest
from pathlib import Path
from branespace.app.runtime.computer.host import resolve_local_computer_host_facts

project=Path(sys.argv[1]).resolve(); selected=Path(sys.argv[2]).resolve()
assert os.geteuid()==os.getuid()!=0 and Path(inspect.getfile(resolve_local_computer_host_facts)).resolve().is_relative_to(Path(sysconfig.get_path('purelib')).resolve())
tests=project/'tests/linux'
sys.path[:0]=[str(project/'plugins/provider.computer.local_linux'),str(tests)]
expected=json.loads(selected.read_text())
suite=unittest.defaultTestLoader.discover(str(tests))

def cases(seq):
    for item in seq:
        if isinstance(item,unittest.TestSuite): yield from cases(item)
        else: yield item.id()
ids=sorted(cases(suite))
if ids!=expected: raise ValueError(f'Native inventory changed {sorted(set(ids)^set(expected))}')
result=unittest.TextTestRunner(verbosity=2).run(suite)
state={'run':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'unexpected_success':len(result.unexpectedSuccesses),'expected_failure':len(result.expectedFailures),'inventory_match':True}
print('LINUX_NATIVE_SUITE='+json.dumps(state,sort_keys=True),flush=True)
if result.testsRun!=len(expected) or not result.wasSuccessful() or result.skipped or result.expectedFailures: raise SystemExit(1)
