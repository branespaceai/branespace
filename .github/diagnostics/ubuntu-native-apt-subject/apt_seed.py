"""Prepare one private offline Ubuntu target seed for the before- or after-signature check."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import tarfile

HERE=Path(__file__).resolve().parent
io=runpy.run_path(str(HERE/'apt_guest_input.py'))
sha=io['sha']

def create_case(args):
    source=args.inputs.resolve(strict=True)
    if args.inputs.is_symlink() or source.parent==source:
        raise ValueError('invalid case root')
    proof=source/'transfer.json'
    if not proof.is_file(): raise ValueError('missing checked transfer document')
    archive=source/'case.tar'
    if sha(archive)!=args.case_sha or sha(proof)!=args.proof_sha:
        raise ValueError('case binding mismatch')
    doc,_=io['verify'](archive,proof,args.proof_sha)
    distro,arch=doc['distribution'],doc['architecture']
    if (args.distribution,args.architecture)!=(distro,arch):
        raise ValueError('signed selection belongs to a different target')
    arch={'arm64':'aarch64','x86_64':'x86_64'}[arch]
    kernel={'ubuntu/24.04':'7.0.0-31-generic','ubuntu/26.04':'7.0.0-30-generic'}[distro]
    dest=args.output.resolve()
    dest.mkdir(mode=0o700)
    deps=args.dependencies.resolve(strict=True)
    index=deps/'SHA256SUMS'
    if index.is_symlink() or sha(index)!=args.deps_sha:
        raise ValueError('offline tool index changed')
    rows=[line.split('  ',1) for line in index.read_text().splitlines()]
    names={name[2:] for expected,name in rows}
    if not 0<len(rows)<=150 or len(names)!=len(rows) or names!={p.name for p in deps.glob('*.deb')}:
        raise ValueError('offline tool roster changed')
    for digest,name in rows:
        leaf=name[2:]
        if not (re.fullmatch(r'[a-z0-9][A-Za-z0-9_.%:+~-]*\.deb',leaf)
                and name=='./'+leaf and re.fullmatch('[a-f0-9]{64}',digest)
                and (deps/leaf).is_file() and not (deps/leaf).is_symlink()
                and sha(deps/leaf)==digest):
            raise ValueError('offline package does not match the reviewed distro set')
    with tarfile.open(dest/'deps.tar','x:',format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(names|{'SHA256SUMS'}):
            p=deps/name
            info=tarfile.TarInfo(name)
            info.mode=0o644
            info.size=p.stat().st_size
            with p.open('rb') as f:tar.addfile(info,f)
    for src,name in ((archive,'case.tar'),(proof,'proof.jsn'),(HERE/'apt_guest_input.py','entry.py'),
                     (HERE/'apt_kernel_guest.sh','guest.sh')):
        try:os.link(src,dest/name)
        except OSError:shutil.copyfile(src,dest/name)
    if doc['stage']=='returned':
        shutil.copyfile(HERE/'apt_lifecycle_guest.py',dest/'life.py')
    if getattr(args,'previous',None):
        assert doc['stage']=='returned' and sha(args.previous)==args.previous_sha
        previous=json.loads(args.previous.read_bytes())
        assert previous['source']==doc['core'] and previous['repository_sha256']==doc['repository'] and previous['selection_sha256']==doc['selection']
        assert previous['stock_manager_authenticated_and_downloaded'] and previous['signer']=='436605859CA9E92B0D52DB1918099D3764EAA143'
        shutil.copyfile(args.previous,dest/'last.jsn')
    text=' '.join((distro,arch,kernel,args.case_sha,args.proof_sha,sha(dest/'deps.tar')))+'\n'
    (dest/'route.txt').write_text(text)
    (dest/'meta-data').write_text('instance-id: branespace-aptnative-'+args.proof_sha[:24]+'\n')
    (dest/'network-config').write_text('version: 2\nethernets: {}\n')
    call='mkdir -p /mnt/braneq; mountpoint -q /mnt/braneq || mount -o ro LABEL=cidata /mnt/braneq; bash /mnt/braneq/guest.sh'
    (dest/'user-data').write_text('#cloud-config\nautoinstall:\n  version: 1\n  early-commands:\n    - [sh, -c, '+json.dumps(call)+']\nruncmd:\n  - [sh, -c, '+json.dumps(call)+']\n')
    receipt={p.name:sha(p) for p in dest.iterdir()}
    if receipt['case.tar']!=args.case_sha or receipt['proof.jsn']!=args.proof_sha:
        raise ValueError('case changed during optical preparation')
    (dest/'CASESUMS').write_text(''.join(f'{v}  {k}\n' for k,v in sorted(receipt.items())))
    print('APT_SEED',distro,arch,doc['stage'],len(rows),sha(dest/'CASESUMS'))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ('inputs','dependencies','output'):p.add_argument('--'+n,type=Path,required=True)
    for n in ('case-sha','proof-sha','deps-sha','distribution','architecture'):p.add_argument('--'+n,required=True)
    p.add_argument('--previous',type=Path);p.add_argument('--previous-sha')
    create_case(p.parse_args())
