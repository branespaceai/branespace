"""Reopen the guest's two public outputs and rebind them to its selected input."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tarfile

def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def read(args):
    proof=json.loads(args.transfer.read_bytes())
    if sha(args.transfer)!=args.transfer_sha:raise ValueError('input transfer changed')
    readback=args.control.read_text().replace('\r','').splitlines()
    _,stage,selection,archive_hash,record_hash,native_hash=next(row.split() for row in readback if row.startswith('APT_NATIVE_ORIGINAL '))
    if readback.count('APT_NATIVE_FINISHED 0')!=1 or sum(x.startswith('APT_NATIVE_FINISHED ') for x in readback)!=1 or sum(x.startswith('APT_NATIVE_ORIGINAL ') for x in readback)!=1:
        raise ValueError('guest result was not uniquely successful')
    if stage!=proof['stage'] or selection!=proof['selection']:raise ValueError('different selected subject')
    if any(not re.fullmatch('[a-f0-9]{64}',v) for v in (archive_hash,record_hash,native_hash)):raise ValueError('bad guest digest')
    if sha(args.archive)!=archive_hash or sha(args.receipt)!=record_hash:raise ValueError('guest/host result bytes differ')
    meta=json.loads(args.receipt.read_bytes())
    if set(meta)!={'stage','selection','transfer','archive','members','nativeSha256'} or (meta['stage'],meta['selection'],meta['transfer'],meta['archive'],meta['nativeSha256'])!=(stage,selection,args.transfer_sha,archive_hash,native_hash):raise ValueError('result subject mismatch')
    names={'selection.json','distribution.json','shell-compatibility.json','compatibility-lock.json','release-admission.json','Packages',
           'Packages.gz','Release','application.deb','native.json'} if stage=='admit' else {'native-signed-readback.json'}
    native_name='native.json' if stage=='admit' else 'native-signed-readback.json'
    if set(meta['members'])!=names or meta['members'][native_name]!=native_hash:raise ValueError('wrong public result shape')
    if stage=='admit' and (meta['members']['selection.json']!=selection or meta['members']['application.deb']!=proof['members']['application.deb']['sha256']):raise ValueError('package or selected controls changed')
    args.output.mkdir(mode=0o700)
    seen=set()
    with tarfile.open(args.archive,'r:') as tar:
        for item in tar:
            if item.name not in names or item.name in seen or not item.isreg() or item.uid or item.gid or item.mode!=0o644 or not 0<item.size<1024**3:
                raise ValueError('unexpected public archive member')
            seen.add(item.name)
            path=args.output/item.name
            with tar.extractfile(item) as f,path.open('xb') as out:
                while body:=f.read(1024**2):out.write(body)
            if sha(path)!=meta['members'][item.name]:raise ValueError('native member changed')
    if seen!=names:raise ValueError('missing public native member')
    native=json.loads((args.output/native_name).read_bytes())
    if native['selection_sha256']!=selection:raise ValueError('native report belongs to different selection')
    if stage=='returned' and native.get('stock_manager_authenticated_and_downloaded') is not True:raise ValueError('stock APT download was not authenticated')
    print('APT_NATIVE_RETURN',proof['distribution'],proof['architecture'],stage,selection,native_hash)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('control','transfer','receipt','archive','output'):p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--transfer-sha',required=True)
    read(p.parse_args())
