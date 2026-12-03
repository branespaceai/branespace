"""Allow only fixed native timings and flags across the host/guest boundary."""
import json
import re
from pathlib import Path
import sys


ERROR_TYPES = {'AssertionError', 'PermissionError', 'FileNotFoundError', 'ModuleNotFoundError',
               'ImportError', 'OSError', 'RuntimeError', 'ValueError', 'KeyError', 'TypeError',
               'CalledProcessError', 'TimeoutExpired', 'OperationalError', 'Other'}


def failure_from(stderr, returncode, elapsed):
    # Keep only numeric positions in the public observer and fixed error labels.
    # The native stderr itself can include a URL, argument or workspace selector.
    detail = {'exit': returncode, 'seconds': elapsed, 'error': 'Other',
              'observerLine': None, 'entrypointUnreadable': False}
    for line in stderr.splitlines():
        frame = re.match(r'^  File "/mnt/braneq/open[.]py", line ([0-9]{1,4}),', line)
        if frame:
            detail['observerLine'] = int(frame[1])
        category = re.match(r'^(?:[A-Za-z_][A-Za-z0-9_]*[.])*([A-Za-z_][A-Za-z0-9_]*)(?::|$)', line)
        if category and category[1] in ERROR_TYPES:
            detail['error'] = category[1]
        if re.search(r": can't open file '/mnt/braneq/open[.]py': \[Errno 13\]", line):
            detail.update(error='PermissionError', entrypointUnreadable=True)
    return admit_failure(detail)


def admit_failure(row):
    assert set(row) == {'exit', 'seconds', 'error', 'observerLine', 'entrypointUnreadable'}
    assert type(row['exit']) is int and 1 <= row['exit'] <= 255
    assert type(row['seconds']) is int and 0 <= row['seconds'] <= 420
    assert row['error'] in ERROR_TYPES and type(row['entrypointUnreadable']) is bool
    assert row['observerLine'] is None or (type(row['observerLine']) is int and 1 <= row['observerLine'] <= 9999)
    if row['entrypointUnreadable']:
        assert row['error'] == 'PermissionError' and row['observerLine'] is None
    return row


def admit(row):
    fixed={'schema':1,'uid':17701,'cpu':'x86_64','networkInterfaces':1,
           'source':'f8582a1f09c04dd92934c11dde187de6f188caef'}
    times=('openSeconds','stopSeconds','readySeconds','browserLaunchSeconds','registrationSeconds')
    flags=('pairingIssued','stopped','conversationPreserved','listenerClosed','passed')
    assert set(row) == set(fixed) | set(times) | set(flags) | {'cpuVendor','kernel','registrations','openExit','openState','openReason'}
    assert re.fullmatch(r'[A-Za-z0-9_]{1,24}', row['cpuVendor'])
    assert re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+[-.0-9a-z]+-generic', row['kernel'])
    assert all(type(row[k]) == type(v) and row[k] == v for k,v in fixed.items())
    assert all(row[k] is None or (type(row[k]) in (int,float) and 0 <= row[k] <= 320) for k in times)
    assert all(type(row[k]) is bool for k in flags)
    assert type(row['registrations']) is int and row['registrations'] in (0,1)
    assert type(row['openExit']) is int and row['openExit'] in (-15,0,1)
    assert row['openReason'] in ('operation_failed','registration_changed','storage_maintenance_required','unknown','other','none')
    assert row['openState'] in ('opened','needs_attention','unclassified')
    if row['passed']:
        assert row['openExit']==0 and row['openState']=='opened' and row['registrations']==1
        assert all(row[k] for k in flags) and all(row[k] is not None for k in times)
    return row


if __name__=='__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'failure':
        path, destination = map(Path, sys.argv[2:4])
        code, elapsed = map(int, sys.argv[4:6])
        with path.open('rb') as raw:
            raw.seek(max(0, path.stat().st_size - 32768))
            row = failure_from(raw.read().decode('utf-8', 'replace'), code, elapsed)
        kind = 'failure'
    else:
        path, destination=map(Path,sys.argv[1:]); assert path.stat().st_size<=1000
        row=admit(json.loads(path.read_bytes()))
        kind = 'result'
    with destination.open('w') as stream:
        stream.write('\nPUBLIC_QA '+kind+' '+json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')
