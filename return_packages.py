"""Return only the two reviewed Windows owner payloads and their pinned installer."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

OWNERS={"direct":"DIRPACK.ZIP","chocolatey":"CHOCPACK.ZIP"}
VOLUME="BRANERETURN"
SS=1024**2

def require(condition):
    if not condition:
        raise ValueError("The returned native payload does not match its measured product inputs")

def make_image(image):
    require(not image.exists())
    with image.open("xb") as stream:stream.truncate(768*SS)
    subprocess.run(["mformat","-i",str(image),"-F","-v",VOLUME,"::"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def block_options(image):
    return ["-blockdev","driver=file,node-name=return-file,filename="+str(image),
            "-blockdev","driver=raw,node-name=return-node,file=return-file"]


def detach(monitor):
    """Release only the completed application handoff USB. The system disk stays attached."""
    monitor.call("device_del",id="bounded_return")
    deadline=time.monotonic()+15
    while any(entry.get("name")=="bounded_return" for entry in monitor.call("qom-list",path="/machine/peripheral")):
        if time.monotonic()>=deadline:
            raise RuntimeError("The fixed Windows return volume was not released")
        time.sleep(.05)
    for node in ("return-node","return-file"):
        monitor.call("blockdev-del",**{"node-name":node})
    nodes={r.get("node-name") for r in monitor.call("query-named-block-nodes",flat=True)}
    require(not nodes.intersection({"return-node","return-file"}))

def strict(raw):
    def unique(pairs):
        require(len(pairs)==len(dict(pairs)))
        return dict(pairs)
    return json.loads(raw,object_pairs_hook=unique)

def copy_verified(image, short, target, sha, size):
    require(0<size<=512*SS and re.fullmatch("[a-f0-9]{64}",sha))
    digest=hashlib.sha256()
    written=0
    with target.open("xb") as dst,subprocess.Popen(["mtype","-i",str(image),"::/"+short],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        while block:=proc.stdout.read(SS):
            written+=len(block)
            if written>size:
                proc.kill();raise ValueError("Native package exceeded its manifest size")
            digest.update(block);dst.write(block)
        require(proc.wait(timeout=10)==0)
    require(written==size and digest.hexdigest()==sha)

def verify_archive(archive,owner,manifest,selection):
    with zipfile.ZipFile(archive) as z:
        rows=z.infolist()
        require(20<len(rows)<=20000)
        names=[row.filename for row in rows]
        require(len(set(name.casefold() for name in names))==len(names))
        require(all(not name.startswith("/") and "\\" not in name and not any(p in (".","..") or ":" in p for p in name.rstrip("/").split("/")) for name in names))
        require(sum(r.file_size for r in rows)<=768*SS)
        require(all(0<=r.file_size<=96*SS and not (r.flag_bits & 1) and not stat.S_ISLNK(r.external_attr>>16) for r in rows))
        require({"bin/Branespace.exe","bin/BranespaceService.exe","runtime/python.exe","starter-plugins.json","distribution.json",
                 "desktop.json","application-assembly.json","release/compatibility-lock.json","release/shell-compatibility.json","release/core.whl"}<=set(names))
        def small(name):
            require(z.getinfo(name).file_size<=8192)
            return strict(z.read(name))
        dist=small("distribution.json")
        require(dist=={"schema":"branespace.application_distribution.v1","version":"0.1.0","origin":"https://branespace.ai","track":"stable",
                "channel":"production","platform":"windows","architecture":"x86_64","revision":1,"installation_owner":owner,
                "signer_sha256":[selection["signer_sha256"]],"compatibility_sha256":"sha256:"+manifest["compatibility_sha256"]})
        for name,expected in {"release/core.whl":selection["wheel_sha256"],"bin/Branespace.exe":selection["launcher_sha256"],
                "bin/BranespaceService.exe":selection["service_sha256"],"release/shell-compatibility.json":manifest["compatibility_sha256"]}.items():
            with z.open(name) as src:require(hashlib.file_digest(src,"sha256").hexdigest()==expected)

def collect(work,selected):
    """Call only after the hypervisor releases its isolated handoff FAT image."""
    image=work/"return.fat";ev=work/"evidence"
    require(image.is_file() and not image.is_symlink())
    require(set(selected)=={"signer_sha256","wheel_sha256","launcher_sha256","service_sha256","installer_sha256"})
    require(all(re.fullmatch("[a-f0-9]{64}",v) for v in selected.values()))
    result={}
    for owner,short in OWNERS.items():
        manifestpath=ev/(owner+"-payload.json")
        if not manifestpath.is_file():continue
        raw=manifestpath.read_bytes();require(0<len(raw)<=4096)
        manifest=strict(raw)
        require(manifest["installer_sha256"]==selected["installer_sha256"])
        with tempfile.TemporaryDirectory(dir=work) as scratch:
            temp=Path(scratch);arc=temp/"application.zip";setup=temp/"BranespaceInstaller.exe"
            copy_verified(image,short,arc,manifest["archive_sha256"],manifest["archive_bytes"])
            copy_verified(image,"INSTALLER.EXE",setup,manifest["installer_sha256"],manifest["installer_bytes"])
            with setup.open("rb") as f:require(f.read(2)==b"MZ")
            verify_archive(arc,owner,manifest,selected)
            dest=work/"returned-packages"/owner;dest.mkdir(mode=0o700,parents=True,exist_ok=False)
            arc.replace(dest/arc.name);setup.replace(dest/setup.name);(dest/"payload.json").write_bytes(raw)
            result[owner]={"archive_sha256":manifest["archive_sha256"],"archive_bytes":manifest["archive_bytes"],
                           "installer_sha256":manifest["installer_sha256"],"manifest_sha256":hashlib.sha256(raw).hexdigest()}
    return result
