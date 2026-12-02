"""Read only the native result and closed public progress values from the private console."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).parent))
from receipt import admit

console, host_status, output = sys.argv[1:]
assert Path(console).stat().st_size <= 1024*1024
rows=[]; events=[]
for line in Path(console).read_bytes().decode('ascii',errors='ignore').splitlines():
    if line.startswith('H1QA result '):
        rows.append(admit(json.loads(line.removeprefix('H1QA result '))))
    elif re.fullmatch(r'H1QA (identity|signed-install|ordinary-session|completed|exit [0-9]{1,3}|failed (identity|keys|install|principal|first-open) [0-9]{1,3}|actor (\w{1,40} [0-9]{1,5} ))',line):
        events.append(line.removeprefix('H1QA '))
assert len(rows)<=1 and len(events)<=12
hardware=dict(api=12,created=True,acceleration='kvm',guestNICs=0,architecture='x86_64')
proof=dict(scope='public-h1-centos-first-open',hardware=hardware,shutdownExit=int(host_status),native=rows[0] if rows else None,stages=events)
folder=Path(output);folder.mkdir();(folder/'first-open.json').write_text(json.dumps(proof,indent=2,sort_keys=True)+'\n')
print(json.dumps(proof,sort_keys=True))
assert host_status=='0' and events[-2:]==['completed','exit 0'] and len(rows)==1 and rows[0]['passed']
