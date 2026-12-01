"""Transport only an authenticated application, official wheel source, native verifier, and public APT data."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile


HERE=Path(__file__).resolve().parent
COMMON={'selection.json','source.pack','native-verifier.tar','original.tgz','native_apt_lane.py','original_application.py'}
PUBLIC_PREFIX='public/production/'

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def unindirected(path, base):
    return path.resolve(strict=True)==base/path.relative_to(base) and path.is_file()

def signed_names(sel):
    distro=sel['distribution']
    arch=sel['architecture']
    family=PUBLIC_PREFIX+'apt/'+distro+'/'+arch+'/'
    dist=family+'dists/production/'
    index=dist+'main/binary-'+{'arm64':'arm64','x86_64':'amd64'}[arch]+'/'
    pkg=family+'pool/'+sel['package_sha256']+'.deb'
    fixed={PUBLIC_PREFIX+'application-key.asc',dist+'InRelease',dist+'Release',index+'Packages',index+'Packages.gz',pkg}
    return fixed,index+'by-hash/SHA256/',pkg

def validate_doc(doc, sel):
    assert set(doc)=={'stage','selection','core','distribution','architecture','tree','sourcePack','originalArchive','repository','members'}
    assert sel['schema']=='branespace.private.linux_010_selection.v1' and sel['distribution'] in {'ubuntu/24.04','ubuntu/26.04'}
    assert sel['architecture'] in {'arm64','x86_64'} and sel['valid_until']==1798718400
    assert (doc['core'],doc['architecture'],doc['distribution'])==(sel['core'],sel['architecture'],sel['distribution'])
    assert re.fullmatch('[a-f0-9]{40}',doc['tree']) and re.fullmatch('[a-f0-9]{40}',doc['core'])
    for k in ('selection','sourcePack','originalArchive'):
        assert re.fullmatch('[a-f0-9]{64}',doc[k])
    members=doc['members']
    assert set(members)>=COMMON and sum(v['bytes'] for v in members.values())<1200*1024**2
    assert all(set(v)=={'bytes','sha256'} and type(v['bytes'])==int and 0<v['bytes']<=1024**3
               and re.fullmatch('[a-f0-9]{64}',v['sha256']) for v in members.values())
    assert members['selection.json']['sha256']==doc['selection'] and members['source.pack']['sha256']==doc['sourcePack']
    assert members['original.tgz']['sha256']==doc['originalArchive']
    assert members['native-verifier.tar']=={'bytes':40960,'sha256':'4732b4b30ca7e9f5ae539242b244c3551381a4e96e70443680bc99a599ab2bae'}
    if doc['stage']=='admit':
        assert doc['repository'] is None and set(members)==COMMON|{'application.deb'}
        pkg='application.deb'
    else:
        assert doc['stage']=='returned' and re.fullmatch('[a-f0-9]{64}',doc['repository'])
        assert members['signed/repository.json']['sha256']==doc['repository']
        fixed,byhash,pkg=signed_names(sel)
        indexes=[k for k in fixed if k.endswith(('/Packages','/Packages.gz'))]
        alias={byhash+members['signed/'+name]['sha256'] for name in indexes}
        assert len(alias)==2 and set(members)==COMMON|{'signed/repository.json'}|{'signed/'+k for k in fixed|alias}
        for name in indexes:
            assert members['signed/'+byhash+members['signed/'+name]['sha256']]==members['signed/'+name]
        pkg='signed/'+pkg
    assert members[pkg]['sha256']==sel['package_sha256']
    return pkg

def inputs(args):
    selected=json.loads(args.selection.read_bytes());stage=args.stage
    assert sha(args.selection)==args.selection_sha256 and sha(args.original)==args.original_sha256 and sha(args.source)==args.source_sha256
    assert sha(args.deb)==selected['package_sha256'] and (stage=='admit')==(args.signed is None and args.repository is None)
    paths={'selection.json':args.selection,'source.pack':args.source,'original.tgz':args.original,'native-verifier.tar':args.control,
           **{name:HERE/name for name in ('native_apt_lane.py','original_application.py')}}
    if stage=='admit':
        paths['application.deb']=args.deb
    else:
        signed=args.signed.resolve(strict=True)
        assert sha(signed/'repository.json')==args.repository
        assert set(p.name for p in signed.iterdir())>={'repository.json','public'}
        assert not any(p.is_symlink() for p in (signed/'public').rglob('*'))
        for path in [signed/'repository.json',*(p for p in (signed/'public').rglob('*') if p.is_file())]:
            assert unindirected(path,signed)
            paths['signed/'+path.relative_to(signed).as_posix()]=path
    assert all(p.is_file() and not p.is_symlink() for p in paths.values())
    doc={'stage':stage,'selection':args.selection_sha256,'core':selected['core'],'distribution':selected['distribution'],
         'architecture':selected['architecture'],'tree':args.tree,'sourcePack':args.source_sha256,'originalArchive':args.original_sha256,
         'repository':args.repository,'members':{n:{'bytes':p.stat().st_size,'sha256':sha(p)} for n,p in sorted(paths.items())}}
    validate_doc(doc,selected)
    args.output.mkdir(mode=0o700)
    selection=args.output/'transfer.json'
    with selection.open('x') as out:print(json.dumps(doc,sort_keys=True,indent=2),file=out)
    archive=args.output/'case.tar'
    with tarfile.open(archive,'x:',format=tarfile.USTAR_FORMAT) as tar:
        for name,path in sorted(paths.items()):
            item=tarfile.TarInfo(name);item.mode=0o644;item.size=doc['members'][name]['bytes']
            with path.open('rb') as f:tar.addfile(item,f)
    verify(archive,selection,sha(selection))
    print('APT_NATIVE_TRANSFER',stage,sha(archive),archive.stat().st_size,sha(selection),flush=True)

def verify(archive,selection,expected,into=None):
    assert sha(selection)==expected and selection.stat().st_size<32768
    doc=json.loads(selection.read_bytes());seen=set();selected=None
    if into:
        into.mkdir(mode=0o700)
    with tarfile.open(archive,'r:') as tar:
        for member in tar:
            key=member.name
            assert key not in seen and key in doc['members'] and member.isreg() and member.uid==member.gid==0
            p=PurePosixPath(key)
            assert p.as_posix()==key and '..' not in p.parts and not p.is_absolute()
            wanted=doc['members'][key]
            assert 0<member.size==wanted['bytes']<1024**3
            seen.add(key)
            digest=hashlib.sha256();raw=bytearray()
            out=None
            if into:
                path=into/key
                path.parent.mkdir(parents=True,exist_ok=True)
                out=path.open('xb')
            try:
                with tar.extractfile(member) as f:
                    while chunk:=f.read(1024**2):
                        digest.update(chunk)
                        if out:out.write(chunk)
                        if key=='selection.json':
                            assert member.size<32768
                            raw.extend(chunk)
            finally:
                if out:out.close()
            assert digest.hexdigest()==wanted['sha256']
            if key=='selection.json':selected=json.loads(raw)
    assert seen==set(doc['members']) and selected
    package=validate_doc(doc,selected)
    return doc,package

def execute(args):
    assert os.getuid()==os.geteuid()>0 and sha(args.archive)==args.archive_sha256
    args.work.mkdir(mode=0o700)
    stage=args.work/'in'
    s,pkg=verify(args.archive,args.selection,args.selection_sha256,stage)
    normal=[sys.executable,'-I','-S','-B',stage/'native_apt_lane.py',s['stage'],
            '--selection',stage/'selection.json','--selection-sha256',s['selection'],'--source-pack',stage/'source.pack',
            '--source-pack-sha256',s['sourcePack'],'--tree',s['tree'],'--control',stage/'native-verifier.tar',
            '--deb',stage/pkg,'--original-app',stage/'original.tgz','--original-app-sha256',s['originalArchive'],'--work',args.work/'native']
    if s['stage']=='returned':normal+=['--public',stage/'signed','--repository-sha256',s['repository']]
    subprocess.run(normal,check=True)
    original=args.work/'native/admission'
    packet=original/'packet'
    files=list(packet.iterdir()) if s['stage']=='admit' else [original/'native-signed-readback.json']
    assert len(files)==(10 if s['stage']=='admit' else 1)
    result=args.work/'result.tar'
    with tarfile.open(result,'x:',format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(files):
            assert path.is_file() and not path.is_symlink()
            item=tarfile.TarInfo(path.name);item.size=path.stat().st_size;item.mode=0o644
            with path.open('rb') as f:tar.addfile(item,f)
    receipt=packet/'native.json' if s['stage']=='admit' else files[0]
    with (args.work/'result.json').open('x') as out:
        print(json.dumps({'stage':s['stage'],'selection':s['selection'],'transfer':args.selection_sha256,'archive':sha(result),
                          'members':{p.name:sha(p) for p in files},'nativeSha256':sha(receipt)},sort_keys=True,indent=2),file=out)
    print('APT_NATIVE_ORIGINAL',s['stage'],s['selection'],sha(result),sha(args.work/'result.json'),sha(receipt),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='operation',required=True)
    send=sub.add_parser('pack')
    send.add_argument('stage',choices=['admit','returned'])
    for k in ('selection','source','control','deb','original','output'):
        send.add_argument('--'+k,type=Path,required=True)
    for k in ('selection-sha256','source-sha256','original-sha256','tree'):
        send.add_argument('--'+k,required=True)
    send.add_argument('--signed',type=Path);send.add_argument('--repository')
    replay=sub.add_parser('unpack-signed-public-for-lifecycle')
    for k in ('work','archive','selection','previous'):
        replay.add_argument('--'+k,required=True,type=Path)
    for k in ('archive-sha256','selection-sha256'):
        replay.add_argument('--'+k,required=True)
    guest=sub.add_parser('execute')
    for k in ('work','archive','selection'):
        guest.add_argument('--'+k,required=True,type=Path)
    for k in ('archive-sha256','selection-sha256'):
        guest.add_argument('--'+k,required=True)
    args=p.parse_args()
    if args.operation=='unpack-signed-public-for-lifecycle':
        assert os.getuid()==os.geteuid()>0 and sha(args.archive)==args.archive_sha256
        args.work.mkdir(mode=0o700)
        doc,_=verify(args.archive,args.selection,args.selection_sha256,args.work/'in')
        old=json.loads(args.previous.read_bytes())
        assert (doc['stage'],old['source'],old['selection_sha256'],old['repository_sha256'],old['distribution'],old['architecture'])==(
            'returned',doc['core'],doc['selection'],doc['repository'],doc['distribution'],doc['architecture'])
        assert old['stock_manager_authenticated_and_downloaded'] and old['signer']=='436605859CA9E92B0D52DB1918099D3764EAA143'
        p=args.work/'native/admission';p.mkdir(mode=0o700,parents=True)
        shutil.copyfile(args.previous,p/'native-signed-readback.json')
    else:(inputs if args.operation=='pack' else execute)(args)
