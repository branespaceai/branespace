"""Allow only fixed native timings and flags across the host/guest boundary."""
import json
import re
from pathlib import Path
import sys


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
    path, destination=map(Path,sys.argv[1:]); assert path.stat().st_size<=1000
    row=admit(json.loads(path.read_bytes()))
    with destination.open('w') as stream:
        stream.write('\nPUBLIC_QA result '+json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')
