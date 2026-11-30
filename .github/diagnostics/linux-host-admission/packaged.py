"""R&D only: exercise a fixed ordinary Ubuntu runner using independently pinned application inputs."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

here=Path(__file__).resolve().parent
checkout=here.parents[2]
sys.path.insert(0,str(checkout))
from tools.web_shell.linux.python_archive import extract_runtime
from tools.web_shell.linux.python_input import input_for_architecture

src=here/'private-cell'
arch=os.uname().machine
if arch not in {'aarch64','x86_64'} or os.getuid()==0 or os.geteuid()==0 or platform.freedesktop_os_release().get('ID')!='ubuntu':
    raise SystemExit('A real ordinary Ubuntu runner is required')
def sha(f):
    with f.open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()
files=json.loads((src/'packet-shas.json').read_text())
if set(files)!={name.name for name in src.iterdir() if name.name!='packet-shas.json'} or not all(sha(src/name)==s for name,s in files.items()):
    raise SystemExit('Private source inputs differ')

with tempfile.TemporaryDirectory(prefix='brane-computer-ordinary-') as name:
    state=Path(name).resolve(); packet=state/'owner';packet.mkdir();(packet/'wheels').mkdir()
    runtime=state/'runtime'; target=input_for_architecture(arch)
    if target.source_sha256!=(src/('runtime-'+arch+'.sha256')).read_text().strip(): raise ValueError('pinned product runtime index differs')
    archive=state/'python.tar.zst'
    with urllib.request.urlopen(target.source_url,timeout=45) as incoming,archive.open('xb') as dest:
        while data:=incoming.read(1048576):
            if dest.tell()+len(data)>180*1024*1024: raise ValueError('runtime transfer exceeds pin bound')
            dest.write(data)
    if sha(archive)!=target.source_sha256: raise SystemExit('Python vendor digest differs')
    extract_runtime(archive,runtime,architecture=arch)
    rows=json.loads((src/('wheels-'+arch+'.json')).read_text()); assert len(rows)==len({r['filename'] for r in rows})==38
    def download(row):
        base=row['filename'];assert Path(base).name==base and base.endswith('.whl') and len(base)<180
        path=packet/'wheels'/base
        if base=='branespace-0.1.0-py3-none-any.whl':
            shutil.copyfile(src/'core-wheel.blob',path)
        else:
            parsed=urllib.parse.urlsplit(row['url']); assert (parsed.scheme,parsed.netloc)==('https','files.pythonhosted.org') and not parsed.query and not parsed.fragment
            with urllib.request.urlopen(row['url'],timeout=45) as incoming,path.open('xb') as dest:
                final=urllib.parse.urlsplit(incoming.geturl());assert (final.scheme,final.netloc)==('https','files.pythonhosted.org')
                while data:=incoming.read(1048576):
                    if dest.tell()+len(data)>row['bytes']: raise ValueError('wheel size exceeds pin')
                    dest.write(data)
        if path.stat().st_size!=row['bytes'] or sha(path)!=row['sha256']: raise ValueError('wheel hash or size differs')
        return path
    with ThreadPoolExecutor(max_workers=5) as pool: list(pool.map(download,rows))
    for key in ('candidate.tgz','previous-candidate.tgz','stewards.tgz','tests.json','owner.py','examine.py','owner-suite.sh','lifecycle.py'):
        shutil.copyfile(src/key,packet/key)
    shutil.copyfile(src/('coordinate-'+arch+'.json'),packet/'cell.json')
    material=sorted(p for p in packet.rglob('*') if p.is_file())
    (packet/'checks.sha256').write_text(''.join(f'{sha(p)}  {p.relative_to(packet)}\n' for p in material))
    print('Authenticated 38 fixed wheels and packaged vendor Python for',arch,flush=True)
    env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','HOME':str(state),'TMPDIR':str(state)}
    subprocess.run(['/bin/bash',str(packet/'owner-suite.sh'),str(state)],env=env,cwd=state,check=True,timeout=105)
