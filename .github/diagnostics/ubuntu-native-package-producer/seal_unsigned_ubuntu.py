"""Close the native Resolute producer's original package and preparation evidence; no signer is involved."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import tarfile

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()
def get(path):
    return json.loads(path.read_bytes())
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--build',type=Path,required=True)
    p.add_argument('--core-source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    root=args.build.resolve(strict=True)
    exp=root/'export'
    orig=root/'work/build/package/preparation.json'
    facts=get(orig)
    doc=get(exp/'native-apt.json')
    deb=exp/'branespace_0.1.0-1_amd64.deb'
    assert sha(deb)==doc['package_sha256']==facts['package_sha256'] and facts['archive_payload_verified'] is True
    assert facts['application_sha256']==doc['app_inventory_sha256'] and facts['apt_hook_sha256']==doc['apt_hook_sha256']
    assert doc['distribution']=='ubuntu/26.04' and doc['observed_native_kernel']=='7.0.0-30-generic' and doc['architecture']=='x86_64'
    names={'application.deb':deb,'preparation.json':orig,'native-apt.json':exp/'native-apt.json','distribution.json':exp/'distribution.json',
           'shell-compatibility.json':exp/'shell-compatibility.json','compatibility-lock.json':exp/'compatibility-lock.json'}
    out=args.output
    out.mkdir(mode=0o700)
    original=out/'original-application.tar.gz'
    transfer=runpy.run_path(str(Path(__file__).with_name('original_application.py')))
    application=transfer['send'](root/'work/build/app',args.core_source,orig,original)
    assert application['originalApplicationSha256']==doc['app_inventory_sha256']
    names[original.name]=original
    assert all(path.is_file() and not path.is_symlink() for path in names.values())
    members={n:{'size':p.stat().st_size,'sha256':sha(p)} for n,p in names.items()}
    packet=out/'unsigned.tar'
    with tarfile.open(packet,'x:',format=tarfile.USTAR_FORMAT) as tar:
        for name,path in sorted(names.items()):
            item=tarfile.TarInfo(name)
            item.size=members[name]['size'];item.mode=0o644
            with path.open('rb') as f: tar.addfile(item,f)
    with tarfile.open(packet,'r:') as tar:
        found=tar.getmembers()
        assert len(found)==len(names) and set(t.name for t in found)==set(names) and all(t.isreg() for t in found)
        for t in found:
            assert t.size==members[t.name]['size'] and hashlib.file_digest(tar.extractfile(t),'sha256').hexdigest()==members[t.name]['sha256']
    receipt={'sha256':sha(packet),'bytes':packet.stat().st_size,'members':members,'core':doc['source_core'],'plugins':doc['source_plugins'],
             'wheel':doc['wheel_sha256'],'native_kernel':doc['observed_native_kernel'],'package':doc['package_sha256'],
             'originalApplication':application,'signed':False}
    with (out/'unsigned.json').open('x') as outp:json.dump(receipt,outp,indent=2,sort_keys=True);outp.write('\n')
    print('NATIVE_UBUNTU_UNSIGNED',receipt['sha256'],sha(out/'unsigned.json'),flush=True)
if __name__=='__main__':main()
