"""Read only the authenticated release inputs named by the independent owner."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile

SHA="02180bc8ff67ba6d224fdd1fbb7fb069ead0915a5c6c48b7502af2435859ab28"
SIZE=202772480
MANIFEST="68b36fef792dd64ff435db7ff170cdbd1ebb460086e1c43f249e344a3d6651f4"
CORE="c01a38159945e2943d4bf03ecf51f9f3b785c6af"
PLUGINS="acfb2b91762cb536f21ee5b95687e2b001a0cb2a"
ALLOWED=set("branespace-0.1.0-py3-none-any.whl compatibility-lock.json guest_ubuntu_prepare.py guest_ubuntu_repository.py integration-contract.md native-payload.tar.gz research_keypair.py run_native_ubuntu.py seal_ubuntu_feed.py shell-compatibility.json shell.tar.gz ubuntu-package-selected.json".split())
def run(source,destination=None):
    if source.stat().st_size != SIZE or hashlib.file_digest(source.open("rb"),"sha256").hexdigest()!=SHA: raise ValueError("Wrong producer input")
    if destination:destination.mkdir(mode=0o700,parents=False,exist_ok=False)
    with tarfile.open(source,"r:") as tar:
        rows=tar.getmembers()
        if len(rows)!=13 or {r.name for r in rows}!=ALLOWED|{"producer-selection.json"} or any(not r.isreg() or r.name.startswith(".") or r.size<=0 or r.size>200*1024**2 for r in rows):
            raise ValueError("Unexpected producer input file")
        raw=tar.extractfile("producer-selection.json").read()
        if hashlib.sha256(raw).hexdigest()!=MANIFEST: raise ValueError("Unexpected input manifest")
        meta=json.loads(raw)
        if set(meta["files"])!=ALLOWED or meta["core"]!=CORE or meta["plugins"]!=PLUGINS or meta["research_only"] is not True: raise ValueError("Wrong native cohort")
        for r in rows:
            expected=meta["files"].get(r.name,{"sha256":MANIFEST,"bytes":len(raw)})
            hasher=hashlib.sha256()
            with tar.extractfile(r) as stream:
                out=(destination/r.name).open("xb") if destination else None
                try:
                    while block:=stream.read(1024**2):
                        hasher.update(block)
                        if out:out.write(block)
                finally:
                    if out:out.close()
            if r.size!=expected["bytes"] or hasher.hexdigest()!=expected["sha256"]: raise ValueError("Wrong size or digest: "+ r.name)
    print("Independently verified 13 public-to-be and private diagnostic input files.",flush=True)
if __name__=="__main__":
    q=argparse.ArgumentParser();q.add_argument("archive",type=Path);q.add_argument("output",nargs="?",type=Path)
    a=q.parse_args();run(a.archive,a.output)

