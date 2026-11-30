"""Exercise the installed Core CLI against all 84 signed releases on the actual machine."""
import argparse
import contextlib
from datetime import UTC, datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_mirror import mirror, TUF, ROLES
from branespace.app.cli.main import main as cli
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.bootstrap.home.paths import ensure_home

OFFICIAL="https://github.com/branespaceai/branespace_plugins"
BUNDLE_SHA="b1c31c3261c56d265e1648b320aafde76d25ce961915bc044d66149103610bac"
WHEEL_SHA="6fd855a84836b23b76fb0b281a6f84452bdbf239bd1dda38ff81ab893af4543c"
ROOT_SHA="df285f01bf09fc4265da7934fa811ac96017cea57d7ba1160834e26d90a4ace5"
PROFILE_SHA="332d9bd1035464261517ba2c88b3906b074dec1b22b0f141e53cdeeb022403c3"
PLUGINS="c73677b736b98bcb35c188d082a51eeaca6b25bc"
CORE="98228132fb50baa2061b337fc3a110c341c577d6"


def digest(raw):
    return sha256(raw).hexdigest()


def save(path, doc):
    with path.open("x", encoding="utf8") as handle:
        json.dump(doc,handle,sort_keys=True,indent=2)
        handle.write("\n")


def normal(*args):
    out=io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code=cli(["plugin-registries", *map(str,args)])
    return code,out.getvalue()


def success(*args):
    code,out=normal(*args)
    if code:
        raise ValueError(f"Normal Core CLI {args[0]} failed ({code}): {out}")
    return out


def value(text,label):
    return json.loads(re.search(rf"^{label}: (.+)$",text,re.M)[1])


def observed_wheel(package):
    import branespace
    assert digest(package.read_bytes())==WHEEL_SHA
    installed=Path(branespace.__file__).resolve().parent.parent
    assert installed.is_relative_to(Path(sys.prefix).resolve()) and installed.name=="site-packages", installed
    with ZipFile(package) as wheel:
        files=[name for name in wheel.namelist() if name.startswith("branespace/") and not name.endswith("/")]
        assert len(files)>1500 and all((installed/name).read_bytes()==wheel.read(name) for name in files)
    return len(files)


def revision(home,sid):
    with select_core_storage(home) as selected:
        with selected.plugin_configuration_storage().session(readonly=True) as db, db.read_snapshot():
            return db.registry_sources.get(sid).revision


def reality(expected):
    architecture={"aarch64":"arm64","AMD64":"x86_64","ARM64":"arm64"}.get(platform.machine(),platform.machine())
    assert expected == f"{sys.platform}-{architecture}", (expected,sys.platform,platform.machine())
    assert sys.version_info[:2] == (3,14) and os.getuid()!=0
    dist={}
    if sys.platform=="linux":
        dist={key:v for key,v in platform.freedesktop_os_release().items() if key in ("ID","VERSION_ID","PRETTY_NAME")}
    return {"sysPlatform":sys.platform, "architecture":architecture,"unameMachine":platform.machine(),
            "kernel":platform.release(),"distribution":dist or {"macOS":platform.mac_ver()[0]},
            "python":platform.python_version(),"uid":os.getuid()}


def verify_output(pins,z,host,home,earlier):
    from branespace.app.runtime.plugins import manifest_io
    from branespace.app.services.extensions.registry_acquisition.commands import receipt_release
    from branespace.kernel.services.extensions.registry_acquisition.facts import read_state
    sid=earlier["sourceId"]; assert earlier["acquirePid"]!=os.getpid()
    inspected=success("inspect",sid,"--home",home)
    assert value(inspected,"source_id")==sid and value(inspected,"enabled") is True
    checked={}
    with select_core_storage(home) as selected:
        with selected.plugin_configuration_storage().session(readonly=True) as db, db.read_snapshot():
            reg=db.registry_sources.get(sid)
            receipts=read_state(db,reg).receipts
            expected={(i,row["version"]) for i,row in pins["packages"].items()
                      if earlier["observations"][i]["accepted"]}
            assert set(receipts)==expected
            for ident,row in pins["packages"].items():
                obs=earlier["observations"][ident]
                lifecycle=db.lifecycle.get(ident)
                if not obs["accepted"]:
                    assert lifecycle is None and obs["archiveGets"]==0,ident
                    checked[ident]={**obs,"receipt":False,"lifecycle":None}
                    continue
                receipt=receipts[ident,row["version"]]
                release=receipt_release(home,reg,receipt)
                assert release==json.loads(z.read("releases/"+ident+".json"))
                assert lifecycle.state.value=="installed" and lifecycle.version==row["version"]
                path=Path(lifecycle.manifest_path).resolve()
                assert path.is_relative_to(home.resolve())
                path_io=getattr(manifest_io,"source_path_for_io",Path)
                assert row["sha256"]==receipt["package_sha256"]==release["package"]["sha256"]
                assert row["manifestSha256"]==receipt["manifest_sha256"]==digest(path_io(path).read_bytes())
                assert release["source"]==row["source"]==json.loads(path_io(path.parent/"SOURCE.json").read_bytes())
                with ZipFile(io.BytesIO(z.read("packages/"+ident+".bspkg"))) as pkg:
                    manifest=json.loads(path_io(path).read_bytes())
                    for member in ["plugin.json", "SOURCE.json", *manifest["runtime_artifacts"]]:
                        assert pkg.read(member)==path_io(path.parent/member).read_bytes(),member
                checked[ident]={**obs,"receipt":True,"lifecycle":"installed","activationPerformed":False,
                                "runtimeArtifacts":len(manifest["runtime_artifacts"]),"manifestSha256":row["manifestSha256"]}
    return checked


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("acquire","readback"))
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--platform",required=True)
    opts=parser.parse_args()
    os.umask(0o077)
    state=opts.state.resolve(); home=state/"disposable-node"
    folder=Path(__file__).resolve().parent
    bundle=folder/"public.zip"; wheel=folder/"branespace-0.1.0-py3-none-any.whl"
    assert digest(bundle.read_bytes())==BUNDLE_SHA
    wheel_files=observed_wheel(wheel)
    host=reality(opts.platform)
    with ZipFile(bundle) as z:
        pins=json.loads(z.read("coordinates.json"))
        assert pins["coreTools"]==CORE and pins["plugins"]==PLUGINS and pins["hostMapSha256"]==PROFILE_SHA
        assert pins["disposableRootSha256"]==ROOT_SHA==digest(z.read("roles/root.json"))
        assert len(pins["packages"])==84
        allowed={"coordinates.json", *("roles/"+r+".json" for r in ROLES),
                 *("releases/"+i+".json" for i in pins["packages"]), *("packages/"+i+".bspkg" for i in pins["packages"])}
        assert len(z.namelist())==len(allowed) and set(z.namelist())==allowed
        if opts.mode=="readback":
            earlier=json.loads((state/"acquired.json").read_bytes())
            checked=verify_output(pins,z,host,home,earlier)
            report={"host":host,"core":CORE,"plugins":PLUGINS,"web":pins["webTools"],"tufRootSha256":ROOT_SHA,
                    "sourceTree":pins["pluginTree"],"inventorySha256":pins["inventorySha256"],"publicBundleSha256":BUNDLE_SHA,
                    "hostMapSha256":PROFILE_SHA,"wheelSha256":WHEEL_SHA,"verifiedInstalledWheelFiles":wheel_files,
                    "freshProcessPid":os.getpid(),"acquisitionPid":earlier["acquirePid"],"registryListenerStopped":True,
                    "sourceId":earlier["sourceId"],"httpsAuthenticated":True,"usedNormalCli":True,
                    "checkedAt":datetime.now(UTC).isoformat(),"packages":checked}
            save(state/"result.json",report)
            print(f"BRANE_READBACK {opts.platform} admitted {sum(r['receipt'] for r in checked.values())} of {len(checked)}",flush=True)
            return
        state.mkdir(mode=0o700)
        initialize_selected_core(ensure_home(home),engine="sqlite")
        observed={}
        with mirror(state,z,pins) as (origin,reads):
            probed=success("probe","--base-url",origin)
            assert value(probed,"registry_id")==pins["registryId"]
            added=success("add","--home",home,"--kind","custom","--base-url",origin,
                          "--display-name","Private native observation","--priority","0","--expected-registry-id",pins["registryId"],
                          "--expected-identity-digest",value(probed,"identity_digest"))
            sid=value(added,"source_id")
            def coord():
                return ("--home",home,"--expected-revision",revision(home,sid))
            assert json.loads(success("acquisition-probe",sid,*coord()))["root_sha256"]==ROOT_SHA
            success("trust",sid,*coord(),"--expected-root-sha256",ROOT_SHA)
            for ident,row in pins["packages"].items():
                allowed=(host["sysPlatform"] in row["host"]["platforms"] and host["architecture"] in row["host"]["architectures"])
                start=len(reads)
                code,out=normal("install",sid,ident,"--version",row["version"],*coord())
                calls=reads[start:]
                descriptors=[path for path,status in calls if status==200 and path.startswith(TUF+"targets/releases/")]
                packages=[path for path,status in calls if status==200 and path.startswith(TUF+"targets/packages/")]
                release=z.read("releases/"+ident+".json")
                assert descriptors==[TUF+f"targets/releases/{ident}/{digest(release)}.{row['version']}.json"],(ident,out[-300:],calls)
                if allowed:
                    assert code==0,(ident,out[-700:])
                    response=json.loads(out)
                    assert response["state"]=="installed" and not response["activation_changed"]
                    assert response["package_sha256"]==row["sha256"] and len(packages)==1
                else:
                    assert code!=0 and "Registry acquisition rejected" in out and not packages,(ident,out,calls)
                observed[ident]={"version":row["version"],"accepted":allowed,"source":row["source"],"archiveSha256":row["sha256"],
                                 "signedHostDeclaration":row["host"],"archiveGets":len(packages),"releaseGets":len(descriptors),"cliExit":code}
        save(state/"acquired.json",{"acquirePid":os.getpid(),"sourceId":sid,"observations":observed})
    subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),"readback",*sys.argv[2:]],check=True)


if __name__=="__main__":
    main()
