"""Transfer the independently assembled original application, separate from the package under inspection."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import tarfile

def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def jsonsha(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def verify_links(records, links):
    """Resolve the same in-application links before and after transfer, even on a read-only check."""
    for name in links:
        target=name
        visited=set()
        while True:
            parts=PurePosixPath(target).parts
            for index in range(1,len(parts)+1):
                component='/'.join(parts[:index])
                assert component in records
                if component in links:
                    assert component not in visited
                    visited.add(component)
                    target=posixpath.normpath(posixpath.join(posixpath.dirname(component),links[component],*parts[index:]))
                    assert not target.startswith(('../','/')) and target!='..'
                    break
                assert index==len(parts) or 'directory' in records[component]
            else:
                assert target in records
                break

def send(app,source,prep,destination):
    """The trusted input is the build directory owned by the independent application preparer."""
    import sys
    sys.path.insert(0,str(source.resolve(strict=True)))
    from tools.web_shell.delivery.linux_package_payload import inventory,inventory_digest
    facts=json.loads(prep.read_bytes())
    original=inventory(app)
    expected=inventory_digest(original)
    assert expected==facts['application_sha256'] and len(original)==facts['application_entries'] and facts['archive_payload_verified']
    with destination.open('xb') as raw, gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0,compresslevel=1) as gz, tarfile.open(fileobj=gz,mode='w|',format=tarfile.PAX_FORMAT) as ts:
        for name,f in original.items():
            item=tarfile.TarInfo('app' if name=='.' else 'app/'+name)
            item.mtime=0
            if 'directory' in f:
                item.type=tarfile.DIRTYPE;item.mode=0o755;ts.addfile(item)
            elif 'link' in f:
                item.type=tarfile.SYMTYPE;item.linkname=f['link'];item.mode=0o777;ts.addfile(item)
            else:
                item.type=tarfile.REGTYPE;item.size=f['size'];item.mode=f['mode']
                with (app/name).open('rb') as content:ts.addfile(item,content)
    public=read(destination,expected)
    assert inventory(app)==original
    return {'originalApplicationSha256':expected,'archiveSha256':sha(destination),'archiveBytes':destination.stat().st_size,
            'entries':len(public),'separatelyAssembledBeforePackage':True}
def read(archive,expected,into=None):
    records={};total=0;links={}
    if into:
        into.mkdir(mode=0o700)
    assert archive.is_file() and not archive.is_symlink() and 0<archive.stat().st_size<1024**3
    with tarfile.open(archive,'r|gz') as tar:
        for i,item in enumerate(tar):
            assert i<50000 and (item.name=='app' or item.name.startswith('app/'))
            path=PurePosixPath(item.name)
            assert path.as_posix()==item.name and not path.is_absolute() and '..' not in path.parts and not any(ord(c)<32 or ord(c)==127 for c in item.name)
            name=PurePosixPath(*path.parts[1:]).as_posix()
            assert name not in records
            parent=PurePosixPath(name).parent.as_posix()
            assert name=='.' or records.get(parent)=={'directory':True,'mode':0o755}
            assert not item.islnk() and item.uid==item.gid==0
            target=into/name if into else None
            if item.isdir():
                assert item.mode==0o755
                if into and name!='.':target.mkdir(mode=0o755)
                if into:target.chmod(item.mode)
                records[name]={'directory':True,'mode':0o755}
            elif item.issym():
                v=item.linkname
                assert v and not v.startswith('/') and not any(ord(c)<32 or ord(c)==127 for c in v)
                normal=posixpath.normpath(posixpath.join(posixpath.dirname(name),v))
                assert normal!='..' and not normal.startswith('../') and not normal.startswith('/')
                links[name]=v;records[name]={'link':v}
            else:
                assert item.isreg() and item.mode in (0o644,0o755) and item.size>=0
                total+=item.size
                assert total<=2*1024**3
                hasher=hashlib.sha256();length=0
                stream=tar.extractfile(item)
                out=target.open('xb') if into else None
                try:
                    while data:=stream.read(1024**2):
                        hasher.update(data);length+=len(data)
                        if out:out.write(data)
                finally:
                    stream.close()
                    if out:out.close()
                assert length==item.size
                if into:target.chmod(item.mode)
                records[name]={'sha256':hasher.hexdigest(),'size':length,'mode':item.mode}
    assert records.get('.')=={'directory':True,'mode':0o755} and jsonsha(records)==expected
    verify_links(records,links)
    if into:
        for name,dest in links.items():(into/name).symlink_to(dest)
        assert all((into/name).resolve(strict=True).is_relative_to(into) for name in links)
    return records
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ('app','source','preparation','output'):p.add_argument('--'+n,type=Path,required=True)
    args=p.parse_args()
    print(json.dumps(send(args.app,args.source,args.preparation,args.output),sort_keys=True))
