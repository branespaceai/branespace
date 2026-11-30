"""Build, inspect, admit and independently test-sign an ordinary Ubuntu Desktop package."""
from __future__ import annotations
import argparse
from datetime import UTC,datetime,timedelta
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile

def digest(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()

def regular(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink !=1:
        raise ValueError("Expected ordinary captured file: "+path.name)
    return path

def build(args):
    os.umask(0o077)
    if os.getuid()==0 or os.getuid()!=os.geteuid() or platform.machine()!="x86_64" or platform.freedesktop_os_release().get("ID")!="ubuntu" or platform.freedesktop_os_release().get("VERSION_ID")!="24.04":
        raise ValueError("Build as the ordinary user on genuine Ubuntu Noble x86-64")
    source=Path(args.core).resolve(strict=True);root=Path(args.out).resolve()
    release=Path(args.release).resolve(strict=True); cap=Path(args.native_payload).resolve(strict=True)
    wheel=Path(args.core_wheel).resolve(strict=True)
    if args.native_sha!=digest(regular(cap)) or args.compatibility_sha!=digest(regular(release/"shell-compatibility.json")):raise ValueError("Transient artifact differs from the selected digest")
    if digest(wheel)!="950e3986cd459ab728e5fcb7834b0b9171ba39cdee923d9ace315698b69cbbbd":raise ValueError("Selected Core changed")
    head=subprocess.check_output(["git","-C",source,"rev-parse","--verify","HEAD^{commit}"],text=True).strip()
    tree=subprocess.check_output(["git","-C",source,"rev-parse","--verify","HEAD^{tree}"],text=True).strip()
    application_source="c718edce8c8967681dd67a98bfe4236189185079"
    if (head,tree)!=("24289794364f27537a5e5f3eb77c686d75b86c56","c829843a0f6ac86a79a869c5f0a7dd480177eae4"):raise ValueError("Package builder changed")
    changes=subprocess.check_output(["git","-C",source,"diff","--name-only",application_source,head],text=True).splitlines()
    if set(changes)!={"tools/web_shell/delivery/linux_package.py","tests/unit/release/web_shell_delivery/linux/test_package.py"}:raise ValueError("Expected package metadata fix only")
    if not args.under_bundled:
        root.mkdir(mode=0o700)
        with tarfile.open(cap,"r:gz") as arc:
            members=arc.getmembers()
            if not 1800 < len(members) <= 50_000 or sum(member.size for member in members)>2*1024**3: raise ValueError("Invalid captured runtime size")
            if any(member.name.split("/")[0]!="prepared" or member.isdev() or member.islnk() for member in members):raise ValueError("Invalid captured runtime member")
            arc.extractall(root,filter="data")
        app=root/"prepared"
        starter=app/"starter"
        for child in starter.iterdir():
            out=app/child.name
            if out.exists() or out.is_symlink():raise ValueError("Starter filename collision")
            child.rename(out)
        starter.rmdir()
        for name in ("bin/branespace","bin/branespace-desktop","desktop/desktop_ui.py","runtime/bin/python3.14","runtime/desktop-runtime.json","starter-plugins.json"):
            regular(app/name)
        names={"compatibility-lock.json","shell-compatibility.json","shell.tar.gz","integration-contract.md"}
        if {x.name for x in release.iterdir()}!=names:raise ValueError("Unexpected Web Shell artifacts")
        attached=app/"release";attached.mkdir(mode=0o700)
        for name in names:shutil.copyfile(regular(release/name),attached/name)
        shutil.copyfile(wheel,attached/"core.whl")
        desktop={"schema":"branespace.desktop_app.v1","compatibility_sha256":"sha256:"+args.compatibility_sha}
        (app/"desktop.json").write_text(json.dumps(desktop,sort_keys=True)+"\n")
        command=[str(app/"runtime/bin/python3.14"),"-I","-B",str(Path(__file__).resolve()),*sys.argv[1:],"--under-bundled"]
        subprocess.run(command,check=True)
        return
    app=root/"prepared"
    if Path(sys.prefix).resolve()!=app/"runtime" or Path(sys.executable).resolve()!=app/"runtime/bin/python3.14":raise ValueError("Wrong native builder interpreter")
    sys.path.insert(0,str(source))
    from branespace.app.runtime.web_shell.installed_core import validate_desktop_runtime_binding
    from branespace.app.runtime.web_shell.runtime_support import current_host,require_supported_host
    from tools.web_shell.delivery import linux_package,linux_repository
    from tools.web_shell.delivery.linux_distribution import write_distribution
    from tools.web_shell.delivery.linux_package_payload import inventory,inventory_digest
    from tools.web_shell.package_apt import build as apt_build
    release_inputs=json.loads((app/"release/compatibility-lock.json").read_bytes())
    record=json.loads((app/"release/shell-compatibility.json").read_bytes())
    if release_inputs["source_pins"]["core"]["commit"]!=application_source or release_inputs["release"]["version"]!="0.1.0":raise ValueError("Crossed release inputs")
    validate_desktop_runtime_binding(release_inputs,preparation_bytes=(app/"runtime/desktop-runtime.json").read_bytes(),starter_bytes=(app/"starter-plugins.json").read_bytes())
    host=current_host()
    print("ACTUAL_NOBLE_SIGNER_HOST",host.operating_system,host.os_version,host.architecture,host.python_version,host.libc_family,host.libc_version,host.systemd_version,flush=True)
    require_supported_host(record["envelope"]["support_profile"],host)
    if apt_build.host_distribution()!="ubuntu/24.04":raise ValueError("Wrong package selection")
    identity=linux_package.PackageCoordinates("branespace","0.1.0",1)
    write_distribution(app,{"origin":"https://graphical-rd.invalid","channel":"staging","track":"preview"},identity=identity,package_format="deb")
    app_digest=inventory_digest(inventory(app))
    result=linux_package.prepare(app=app,workspace=root/"package",expected_sha256=app_digest,package_format="deb",package_name="branespace",package_revision=1)
    if result["apt_distribution"]!="ubuntu/24.04" or (result["architecture"],result["package_coordinates"]["deb_version"])!=("x86_64","0.1.0-1"): raise ValueError("Built native package targets a different ABI")
    print("REAL_INSTALLED_APP_BUILT",result["package_sha256"],result["apt_hook_sha256"],flush=True)
    key_home=root/"disposable-signer";key_home.mkdir(mode=0o700)
    gpg=["/usr/bin/gpg","--batch","--homedir",str(key_home)]
    try:
        subprocess.run([*gpg,"--pinentry-mode","loopback","--passphrase","","--quick-generate-key","Branespace local Ubuntu graphical rehearsal","ed25519","sign","1d"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
        listing=subprocess.check_output([*gpg,"--with-colons","--list-keys"],stderr=subprocess.DEVNULL,timeout=10)
        fpr,=[row.split(":")[9] for row in listing.decode().splitlines() if row.startswith("fpr:")]
        # The normal signer independently validates the archive, verifies the real application and rechecks its complete inventory.
        signed=linux_repository.prepare_repository(app=app,artifact=Path(result["package"]),workspace=root/"repository",package_format="deb",
            signing_home=key_home,fingerprint=fpr,valid_until=int((datetime.now(UTC)+timedelta(hours=3)).timestamp()),
            expected_application_sha256=app_digest,expected_package_sha256=result["package_sha256"],expected_apt_hook_sha256=result["apt_hook_sha256"],package_name="branespace",package_revision=1)
    finally:
        subprocess.run(["/usr/bin/gpgconf","--homedir",str(key_home),"--kill","gpg-agent"],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    assert signed["release_qualified"] is False and signed["publication_eligible"] is False and signed["uploaded"] is False
    transfer=root/"transfer";transfer.mkdir(mode=0o700);shutil.copytree(root/"repository/public/staging",transfer/"staging")
    pkg,=(transfer/"staging/apt/x86_64/pool").glob("*.deb")
    if digest(pkg)!=result["package_sha256"]:raise ValueError("Signed package differs")
    own={"release_qualified":False,"source_core":application_source,"source_packager":head,"source_plugins":"7447c721106e23ad435c2ff8e8e9dd8314a2b21b","version":"0.1.0-1",
         "package_sha256":digest(pkg),"apt_hook_sha256":result["apt_hook_sha256"],"compatibility_sha256":args.compatibility_sha,
         "native_archive_sha256":args.native_sha,"application_sha256":app_digest,"signed_apt_distribution":result["apt_distribution"],
         "core_wheel_sha256":digest(wheel),"signed_repo_fingerprint":fpr,"admission":json.loads((root/"repository/release-admission.log").read_bytes()),
         "architecture":result["architecture"],"native_package":pkg.name}
    if own["admission"]!={"state":"verified"}:raise ValueError("Real native admission did not succeed")
    (transfer/"research.json").write_text(json.dumps(own,indent=2)+"\n")
    print("GENUINE_RND_SIGNED_PACKAGE",json.dumps(own),flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("core","native-payload","native-sha","release","compatibility-sha","core-wheel","out"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--under-bundled",action="store_true")
    build(p.parse_args())
