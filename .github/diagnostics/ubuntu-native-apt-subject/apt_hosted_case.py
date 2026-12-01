"""Seal or verify a public-only hosted target input without running its content."""
import argparse
from pathlib import Path
import runpy
import shutil
import tarfile

ops=runpy.run_path(str(Path(__file__).with_name('apt_guest_input.py')))
sha=ops['sha']

def original(root,case,proof):
    a,d=root/'case.tar',root/'transfer.json'
    if {p.name for p in root.iterdir()}!={'case.tar','transfer.json'} or a.is_symlink() or d.is_symlink():
        raise ValueError('unexpected hosted input')
    if sha(a)!=case or sha(d)!=proof:raise ValueError('hosted native input changed')
    return ops['verify'](a,d,proof)[0]

def send(args):
    doc=original(args.directory,args.case_sha,args.proof_sha)
    if doc['architecture']!='x86_64':raise ValueError('hosted route is the selected x86_64 guest')
    with tarfile.open(args.archive,'x:',format=tarfile.USTAR_FORMAT) as tar:
        for name in ('case.tar','transfer.json'):
            path=args.directory/name
            item=tarfile.TarInfo(name);item.size=path.stat().st_size;item.mode=0o644
            with path.open('rb') as f:tar.addfile(item,f)
    print('APT_HOSTED_INPUT',doc['stage'],doc['distribution'],args.archive.stat().st_size,sha(args.archive))

def receive(args):
    if sha(args.archive)!=args.archive_sha:raise ValueError('wrong signed data carrier')
    args.directory.mkdir(mode=0o700)
    with tarfile.open(args.archive,'r:') as tar:
        for item in tar:
            if item.name not in {'case.tar','transfer.json'} or not item.isreg() or item.uid or item.gid or item.mode!=0o644 or not 0<item.size<1300*1024**2:
                raise ValueError('unexpected hosted carrier member')
            with tar.extractfile(item) as f,(args.directory/item.name).open('xb') as out:shutil.copyfileobj(f,out)
    doc=original(args.directory,args.case_sha,args.proof_sha)
    if doc['architecture']!='x86_64':raise ValueError('wrong CPU')
    print('APT_HOSTED_READBACK',doc['stage'],doc['distribution'],doc['selection'])

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=('send','receive'))
    p.add_argument('--directory',type=Path,required=True)
    p.add_argument('--archive',type=Path,required=True)
    p.add_argument('--archive-sha')
    p.add_argument('--case-sha',required=True)
    p.add_argument('--proof-sha',required=True)
    a=p.parse_args()
    (send if a.mode=='send' else receive)(a)
