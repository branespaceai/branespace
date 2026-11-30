"""Read reviewed, public upstream archives strictly by their fixed SHA-256."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import urllib.error
import urllib.parse
import urllib.request
HERE=Path(__file__).resolve().parent
RAW="https://raw.githubusercontent.com/astral-sh/python-build-standalone/9e40cba825ca0997a01cab9f60a0b15ffb976af2/pythonbuild/downloads.json"
GIT="https://codeload.github.com/python/cpython-source-deps/tar.gz/refs/tags/"
SF="https://prdownloads.sourceforge.net/tcl/"
TCL=("tcl9.0.4-src.tar.gz","tk9.0.4-src.tar.gz")
CPY="https://github.com/astral-sh/python-build-standalone/releases/download/20261013/cpython-3.14.8%2B20261013-x86_64-unknown-linux-gnu-pgo%2Blto-full.tar.zst"
SOURCES={
 "python-full.tar.zst":([CPY],"6ea47477c59736c51914214a1608cc4fceb37a238e5b0ba6bb351bb665d6aca6",256*1024**2),
 "standalone-downloads.json":([RAW],"0a176490488b79448ef66087e480bf0966c8450849ff0c168a9a26cd1756abea",256*1024),
 "zstd.tar.gz":([GIT+"zstd-1.5.7"],"f24b52470d12f466e9fa4fcc94e6c530625ada51d7b36de7fdc6ed7e6f499c8e",8*1024**2),
 "zlib-ng.tar.gz":([GIT+"zlib-ng-2.2.4"],"00bbd88709bc416cb96160ab61d3e1c8f76e106799af7328d0fe434dc7dd5004",8*1024**2),
 "tcl.tar.gz":([SF+TCL[0],"https://downloads.sourceforge.net/project/tcl/Tcl/9.0.4/"+TCL[0]],"d0aed49230bc02a65c1e0229e65f34590a4b037ec40d546f32573b467f7551ea",16*1024**2),
 "tk.tar.gz":([SF+TCL[1],"https://downloads.sourceforge.net/project/tcl/Tcl/9.0.4/"+TCL[1]],"d7a146d2917eb8b5cc95276dbf0e3d03c7464d2b19c1675357857c989301dbb4",16*1024**2),
 "unixODBC.tar.gz":(["https://www.unixodbc.org/unixODBC-2.3.14.tar.gz"],"4e2814de3e01fc30b0b9f75e83bb5aba91ab0384ee951286504bb70205524771",8*1024**2)
}
def hash_file(file):
    with file.open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()
def copy_verified(file,sha,target):
    if hash_file(file)!=sha: raise ValueError("Captured input has unexpected digest: "+target.name)
    shutil.copyfile(file,target)
def fetch(target,urls,sha,maximum):
    if target.exists():
        if target.stat().st_size<=maximum and hash_file(target)==sha: return
        raise ValueError("Refusing existing mismatch: "+target.name)
    last_message=""
    for url in urls:
        try:
            request=urllib.request.Request(url,headers={"User-Agent":"Branespace-private-RD/0.1 (archive verification)"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=25) as response:
                if urllib.parse.urlsplit(response.geturl()).scheme!="https": raise ValueError("HTTPS required")
                with target.open("xb") as dest:
                    count=0
                    while chunk:=response.read(1024*1024):
                        count+=len(chunk)
                        if count>maximum: raise ValueError("Upstream size limit exceeded")
                        dest.write(chunk)
            if hash_file(target)!=sha: raise ValueError("Upstream digest differs")
            return
        except (OSError,urllib.error.URLError,ValueError) as exc:
            target.unlink(missing_ok=True)
            last_message=type(exc).__name__+" "+str(exc)
    raise RuntimeError(target.name+": "+last_message)
def main():
    parser=argparse.ArgumentParser();parser.add_argument("output",type=Path)
    parser.add_argument("--core-wheel",type=Path)
    parser.add_argument("--source-only",action="store_true");parser.add_argument("--reuse-sources",type=Path)
    args=parser.parse_args();os.umask(0o077);args.output.mkdir(exist_ok=True,mode=0o700)
    tasks=[]
    for name,(urls,sha,size) in SOURCES.items():
        target=args.output/name
        if args.reuse_sources and (prior:=args.reuse_sources/name).exists():
            if not target.exists():copy_verified(prior,sha,target)
        tasks.append((target,urls,sha,size))
    if not args.source_only:
        wheels=args.output/"wheels";wheels.mkdir(mode=0o700,exist_ok=True)
        for row in json.loads((HERE/"desktop-wheel-inputs.json").read_bytes()):
            target=wheels/row["filename"]
            if row["name"]=="branespace":
                if args.core_wheel is None: raise ValueError("Select exact Core wheel")
                if not target.exists(): copy_verified(args.core_wheel,row["sha256"],target)
                if hash_file(target)!=row["sha256"]: raise ValueError("Core digest differs")
            else:
                tasks.append((target,[row["url"]],row["sha256"],row["bytes"]))
    failures=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        running={pool.submit(fetch,*task):task[0] for task in tasks}
        for result in concurrent.futures.as_completed(running):
            item=running[result]
            try:result.result(); print(item.name,hash_file(item),flush=True)
            except Exception as exc:failures.append(str(exc))
    if failures: raise SystemExit("\n".join(failures))
if __name__=="__main__":main()
