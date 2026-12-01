"""Choose the most complete genuine dpkg database in the reviewed Ubuntu live layers."""
import re
import sys
from pathlib import Path
root,output=map(Path,sys.argv[1:])
candidates=[]
for path in root.glob('*.status'):
    data=path.read_bytes()
    installed = {r.group(1) for r in re.finditer(rb'(?m)^Package: ([^\n]+)\n(?:(?!\n\n)[\s\S])*?^Status: install ok installed$', data)}
    print('DESKTOP_DPKG_LAYER',path.name,len(installed),flush=True)
    if {b'gnome-shell',b'gdm3',b'ubuntu-session'} <= installed:
        candidates.append((len(installed),path.name,path))
if not candidates:
    raise SystemExit("Signed media contained no GNOME desktop dpkg database")
count,label,chosen=max(candidates)
output.write_bytes(chosen.read_bytes())
print('DESKTOP_DPKG_SNAPSHOT',label,count,flush=True)
