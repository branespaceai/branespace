"""Assemble only the two selected Windows owners after observing the genuine client."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import string
import subprocess
import sys
import tempfile
import time
import zipfile

OWNERS=("direct","chocolatey")
HEX=re.compile("[a-f0-9]{64}")
PREPARED={"core-source.zip","source-inventory.json","source-pair.json","prepare_native_guest.py","direct/windows-inputs.zip","chocolatey/windows-inputs.zip","client_build.py","source_capsule.py","pack_bridge.py","provider-protocol.zip"}
RELEASE={owner+"/release-inputs.zip" for owner in OWNERS}
MB=1024**2

def need(test):
    if not test:raise ValueError("Native Windows handoff differs from the selected release inputs")

def sha(path):
    with path.open("rb") as s:return hashlib.file_digest(s,"sha256").hexdigest()

def read_selection(path,limit):
    def unique(pairs):
        need(len(pairs)==len(dict(pairs)));return dict(pairs)
    raw=path.read_bytes();need(0<len(raw)<=limit)
    return json.loads(raw,object_pairs_hook=unique)

def wait_drive(label,minutes):
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.GetLogicalDrives.restype=wintypes.DWORD
    k.GetVolumeInformationW.argtypes=[wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),ctypes.POINTER(wintypes.DWORD),ctypes.POINTER(wintypes.DWORD),wintypes.LPWSTR,wintypes.DWORD]
    k.GetVolumeInformationW.restype=wintypes.BOOL
    k.GetDriveTypeW.argtypes=[wintypes.LPCWSTR];k.GetDriveTypeW.restype=wintypes.UINT
    deadline=time.monotonic()+minutes*60
    while time.monotonic()<deadline:
        matches=[]
        for n,drive in enumerate(string.ascii_uppercase):
            if not k.GetLogicalDrives()&(1<<n):continue
            root=drive+":\\"
            if k.GetDriveTypeW(root) not in ((2,3) if label=="BRANERETURN" else (5,)):continue
            name=ctypes.create_unicode_buffer(40);fs=ctypes.create_unicode_buffer(30)
            if k.GetVolumeInformationW(root,name,len(name),None,None,None,fs,len(fs)) and name.value==label:
                if label=="BRANERETURN":need(fs.value=="FAT32")
                matches.append(Path(root))
        if matches:need(len(matches)==1);return matches[0]
        time.sleep(1)
    raise TimeoutError("Bounded owner-delivered Windows media is unavailable")

def safe_source(zpath,target,expected):
    root=target.resolve();root.mkdir(mode=0o700)
    with zipfile.ZipFile(zpath) as z:
        entries=z.infolist()
        need({e.filename for e in entries}==set(expected) and len(entries)==len(expected))
        need(sum(e.file_size for e in entries)<=192*MB)
        for e in entries:
            p=PurePosixPath(e.filename)
            need(p.as_posix()==e.filename and not p.is_absolute() and not any(x in (".","..",".git") or "\\" in x or ":" in x for x in p.parts) and not e.is_dir() and not stat.S_ISLNK(e.external_attr>>16))
            dest=root.joinpath(*p.parts);dest.parent.mkdir(parents=True,exist_ok=True)
            with z.open(e) as src,dest.open("xb") as dst:shutil.copyfileobj(src,dst)
            need(sha(dest)==expected[e.filename])

def capture_json(path,name):
    raw=path.read_bytes();need(len(raw)<=4096)
    row={"name":name,"sha256":hashlib.sha256(raw).hexdigest(),"contents":base64.b64encode(raw).decode("ascii")}
    with open(r"\\.\COM1","wb",buffering=0) as serial:
        serial.write(("BRANE-RD-PRODUCT-v1 "+json.dumps(row,separators=(",",":"))+"\r\n").encode("ascii"))

def capture_recipe(path):
    raw=path.read_bytes();need(512<=len(raw)<=132*1024)
    h=hashlib.sha256(raw).hexdigest()
    with open(r"\\.\COM1","wb",buffering=0) as serial:
        for offset in range(0,len(raw),6000):
            msg={"sha256":h,"length":len(raw),"offset":offset,"data":base64.b64encode(raw[offset:offset+6000]).decode("ascii")}
            serial.write(("BRANE-RD-RECIPE-v1 "+json.dumps(msg,separators=(",",":"))+"\r\n").encode("ascii"))

def run(argv,cwd,seconds):
    result=subprocess.run([str(x) for x in argv],cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=seconds)
    need(result.returncode==0)

def checked_files(area,files,expected):
    need(set(files)==expected)
    for entry,digest in files.items():need(HEX.fullmatch(digest) and sha(area/entry)==digest)

def copy_flush(src,dest):
    with src.open("rb") as i,dest.open("xb") as o:
        shutil.copyfileobj(i,o,MB);o.flush();os.fsync(o.fileno())

def provider_checks(source,folder,plugin_commit):
    with zipfile.ZipFile(source) as z:
        info=z.getinfo("source-hashes.json");need(info.file_size<=16384)
        raw=z.read(info);lock=json.loads(raw)
    need(lock["commits"]=={"baseline":"7447c721106e23ad435c2ff8e8e9dd8314a2b21b","candidate":plugin_commit})
    safe_source(source,folder,{**lock["sources"],"source-hashes.json":hashlib.sha256(raw).hexdigest()})
    def probe(mode):
        res=subprocess.run([sys.executable,"-I","-B",str(folder/"native_provider_check.py"),mode],cwd=folder,capture_output=True,timeout=135)
        need(res.returncode==0 and len(res.stdout)<24576)
        return json.loads(res.stdout)
    old=probe("baseline");candidate=probe("candidate")
    principal=candidate["principal"]
    wanted=["10.0.26300","nt.26300.product.1","x86_64"]
    need(old["registered_calls"]==[] and old["registration"]=="LocalWindowsProviderUnavailableError")
    need(candidate["registered_calls"]==["capability","resource","contract"])
    need(candidate["registration"]=="registered" and candidate["declaration_matches_core"] and candidate["independent_core"]==wanted and
         candidate["architecture"]=="x86_64" and candidate["abi"]=="cp314-win_amd64" and not principal["admin_group_present"]
         and not principal["elevated"] and principal["elevation_type"]==1 and principal["primary"] and principal["session"]>0)
    progress("computer_provider",baseline_refused=True,candidate_registered=True,registered_calls=3,matched_core=True,standard=True)
    cases=probe("suite");need(cases["count"]==22 and cases["successful"] and cases["errors"]==cases["skipped"]==cases["failed"]==0)
    progress("computer_provider_tests",passed=True,count=22,skipped=0,failures=0,errors=0)

def perform(kit,rows):
    before=wait_drive("BRANEPREP",12);research=read_selection(kit/"prepared-tuple.json",4096)
    need(set(research)=={"core","plugins","files"} and re.fullmatch("[a-f0-9]{40}",research["core"]) and re.fullmatch("[a-f0-9]{40}",research["plugins"]))
    checked_files(before,research["files"],PREPARED)
    root=Path(tempfile.mkdtemp(prefix="brw-")).resolve()
    repo=root/"r"
    inventory=read_selection(before/"source-inventory.json",4*MB)
    need(inventory["core"]==research["core"] and inventory["schema"]=="branespace.private-windows-source.v1")
    safe_source(before/"core-source.zip",repo,inventory["files"])
    sys.path.insert(0,str(before))
    from source_capsule import verify
    verify(repo,before/"source-inventory.json",research["files"]["source-inventory.json"],research["core"])
    sys.path.insert(0,str(repo))
    import importlib.util
    dependency_probe=kit/"qualified_runtime.py"
    need(sha(dependency_probe)==read_selection(kit/"inputs.json",32768)["kit_files"]["qualified_runtime.py"])
    dspec=importlib.util.spec_from_file_location("vendor_prerequisite",dependency_probe)
    dependency=importlib.util.module_from_spec(dspec);dspec.loader.exec_module(dependency)
    dependency.check(root,progress)
    provider_checks(before/"provider-protocol.zip",root/"computer",research["plugins"])
    direct_path=before/"direct/windows-inputs.zip"
    if shutil.disk_usage(root).free<2*1024**3:raise RuntimeError("Native release preparation needs space on its disposable volume")
    native=root/"n"
    run([sys.executable,"-I","-B",before/"prepare_native_guest.py","--repo",repo,"--inventory",before/"source-inventory.json","--inventory-sha256",
        research["files"]["source-inventory.json"],"--core",research["core"],"--plugins",research["plugins"],"--direct",direct_path,"--pair",before/"source-pair.json",
        "--pair-sha256",research["files"]["source-pair.json"],"--output",native],root,500)
    report=read_selection(native/"result.json",32768)
    need(report["passed"] is True and report["core_commit"]==research["core"] and report["plugins_commit"]==research["plugins"])
    prepared=native/"application";prepared_archive=native/"prepared-runtime.zip";prepared_sha=sha(prepared_archive)
    need(report["prepared_archive"]["sha256"]==prepared_sha)
    info=read_selection(before/"source-pair.json",8192)
    wheel=native/"inputs/wheels"/info["core_wheel"];python=prepared/"runtime/python.exe"
    need(sha(wheel)==info["wheel_sha256"]==json.loads((kit/"inputs.json").read_bytes())["wheel_sha256"])
    desktop=native/"records/desktop-inputs.json";need(sha(desktop)==report["desktop_inputs_sha256"])
    capture_json(desktop,desktop.name)
    rec=root/"typed-native.jsonl"
    with rec.open("x",encoding="utf8") as s:
        for row in rows:s.write(json.dumps(row,sort_keys=True,separators=(",",":"))+"\n")
    initial_target=root/"native-target.json"
    run([python,"-I","-B",before/"client_build.py","target","--repo",repo,"--source-manifest",before/"source-inventory.json",
        "--source-manifest-sha256",research["files"]["source-inventory.json"],"--core",research["core"],"--plugins-commit",research["plugins"],
        "--distribution","production","--owner","direct","--revision","1","--receipt",rec,"--receipt-sha256",sha(rec),"--wheel",wheel,
        "--shell",kit/"built-shell.tar.gz","--output",initial_target],root,60)
    native_target=sha(initial_target)
    with open(r"\\.\COM1","wb",buffering=0) as serial:
        serial.write(("BRANE-RD-GUEST-v1 "+json.dumps({"phase":"desktop_target","sha256":native_target},separators=(",",":"))+"\r\n").encode("ascii"))
    inbound=wait_drive("BRANEREL",22)
    late=read_selection(inbound/"release-selection.json",4096)
    need(set(late)=={"core","plugins","desktop_inputs_sha256","target_sha256","files","compatibility"})
    need(late["core"]==research["core"] and late["plugins"]==research["plugins"] and late["desktop_inputs_sha256"]==sha(desktop) and late["target_sha256"]==native_target and set(late["compatibility"])==set(OWNERS))
    checked_files(inbound,late["files"],RELEASE)
    outbox=wait_drive("BRANERETURN",3)
    for owner in OWNERS:
        identity=late["compatibility"][owner];need(re.fullmatch("sha256:[a-f0-9]{64}",identity))
        output=root/owner
        run([python,"-I","-B",before/"client_build.py","assembly","--repo",repo,
            "--source-manifest",before/"source-inventory.json","--source-manifest-sha256",research["files"]["source-inventory.json"],
            "--core",research["core"],"--plugins-commit",research["plugins"],"--distribution","production","--owner",owner,"--revision","1",
            "--receipt",rec,"--receipt-sha256",sha(rec),"--wheel",wheel,"--shell",kit/"built-shell.tar.gz","--desktop-inputs",desktop,
            "--desktop-inputs-sha256",sha(desktop),"--source-archive",before/(owner+"/windows-inputs.zip"),"--source-sha256",research["files"][owner+"/windows-inputs.zip"],
            "--prepared-archive",prepared_archive,"--prepared-sha256",prepared_sha,
            "--release-archive",inbound/(owner+"/release-inputs.zip"),"--release-sha256",late["files"][owner+"/release-inputs.zip"],
            "--compatibility-sha256",identity,"--target-sha256",native_target,"--output",output],root,420)
        pay=output/"payload";manifest=read_selection(pay/"payload.json",4096)
        need(manifest["compatibility_sha256"]==identity.removeprefix("sha256:") and
             sha(pay/"application.zip")==manifest["archive_sha256"] and sha(pay/"BranespaceInstaller.exe")==manifest["installer_sha256"])
        copy_flush(pay/"application.zip",outbox/("DIRPACK.ZIP" if owner=="direct" else "CHOCPACK.ZIP"))
        if owner=="direct":copy_flush(pay/"BranespaceInstaller.exe",outbox/"INSTALLER.EXE")
        else:need(sha(outbox/"INSTALLER.EXE")==manifest["installer_sha256"])
        capture_json(pay/"payload.json",owner+"-payload.json")
        if owner=="chocolatey":
            rendered=root/"recipe";selected=root/"recipe-source.zip"
            signer=read_selection(kit/"selected-application.json",2048)["signer_sha256"]
            run([python,"-B","-m","tools.web_shell.windows.signing.chocolatey_recipe","render","--manifest",pay/"payload.json",
                "--sha256",sha(pay/"payload.json"),"--revision","1","--production-archive",pay/"application.zip",
                "--signer-sha256",signer,"--output",rendered],repo,75)
            run([python,"-I","-B",before/"pack_bridge.py","select","--recipe",rendered,"--core",research["core"],
                "--manifest-sha",sha(pay/"payload.json"),"--scope","real-owner","--output",selected],root,40)
            capture_recipe(selected)
    # Signed install material is independently returned by the authenticated owner.
    # Nothing in this assembly worker approves Windows elevation or an instance.
    return root

def progress(phase,**record):
    row={"phase":phase,**record}
    with open(r"\\.\COM1","wb",buffering=0) as serial:
        serial.write(("BRANE-RD-GUEST-v1 "+json.dumps(row,separators=(",",":"))+"\r\n").encode("ascii"))

def install(kit,root):
    # The host reserves the last three minutes of the 90-minute job for closing and evidence transfer.
    # Wait for the admitted signature inside that existing outer budget.
    media=wait_drive("BRANESIGN",90)
    payload=root/"direct/payload";raw_manifest=payload/"payload.json"
    release=read_selection(media/"catalog-selection.json",4096)
    need(set(release)=={"schema","owner","manifest_sha256","catalog_sha256","installer_script_sha256"})
    need(release["schema"]=="branespace.private.windows-installed-smoke.v1" and release["owner"]=="direct" and release["manifest_sha256"]==sha(raw_manifest))
    need(sha(media/"direct/payload.cat")==release["catalog_sha256"] and sha(media/"direct/install.ps1")==release["installer_script_sha256"])
    copy_flush(media/"direct/payload.cat",payload/"payload.cat")
    need({x.name for x in payload.iterdir()}=={"payload.json","payload.cat","BranespaceInstaller.exe","application.zip"})
    before=Path(os.environ["ProgramFiles"])/"Branespace"
    if before.exists():raise ValueError("Clean direct application install required")
    powershell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    # The selected files came from the native assembly and an owner-authenticated
    # read-only CD. UAC and any first-use publisher decision remain interactive.
    selected=read_selection(kit/"selected-application.json",2048)
    need(selected["signer_sha256"]=="c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af")
    def ps_literal(value):
        value=str(value)
        need("\0" not in value and "\r" not in value and "\n" not in value)
        return "'"+value.replace("'","''")+"'"
    stage=r"""
    $ErrorActionPreference='Stop'
    $file=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) ('Branespace-install-'+[guid]::NewGuid()+'.ps1')
    try {
      Copy-Item -LiteralPath $source -Destination $file -ErrorAction Stop
      if (-not (Get-Item -LiteralPath $file -Stream * | Where-Object Stream -eq 'Zone.Identifier')) {
        Set-Content -LiteralPath $file -Stream Zone.Identifier -Encoding Ascii -Value '[ZoneTransfer]','ZoneId=3'
      }
      $digest=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
      if ($digest -cne $selectedDigest) { throw 'The installer differs from the reviewed bytes.' }
      $signature=Get-AuthenticodeSignature -LiteralPath $file
      if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or !$signature.TimeStamperCertificate) {
        throw 'Windows could not verify the signed installer.'
      }
      $sha=[Security.Cryptography.SHA256]::Create()
      try{$cert=[BitConverter]::ToString($sha.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','').ToLowerInvariant()}finally{$sha.Dispose()}
      if($cert -cne $selectedPublisher){throw 'The installer publisher does not match the release.'}
      $policy=@(Get-ExecutionPolicy -List)
      if($policy.Count -ne 5){throw 'The configured Windows policy could not be read.'}
      $options=@()
      if(-not ($policy | Where-Object ExecutionPolicy -ne 'Undefined')){$options=@('-ExecutionPolicy','AllSigned')}
      $powershell=Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
      & $powershell -NoProfile @options -File $file -Action Install -PayloadDirectory $payload
      $code=$LASTEXITCODE
    } finally {
      if($file -and (Test-Path -LiteralPath $file)){Remove-Item -LiteralPath $file -Force}
    }
    exit $code
    """
    values={"source":media/"direct/install.ps1","payload":payload,"selectedDigest":release["installer_script_sha256"],"selectedPublisher":selected["signer_sha256"]}
    # Only immutable program paths and public release digests reach child argv.
    stage="".join("$"+name+"="+ps_literal(value)+";" for name,value in values.items())+stage
    encoded=base64.b64encode(stage.encode("utf-16-le")).decode("ascii")
    ps="$ErrorActionPreference='Stop';$p=Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList @('-NoLogo','-NoProfile','-EncodedCommand','"+encoded+"') -Verb RunAs -PassThru;$p.WaitForExit();exit $p.ExitCode"
    progress("direct_installer_review",available=True)
    result=subprocess.run([str(powershell),"-NoProfile","-NonInteractive","-Command",ps],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=420)
    need(result.returncode==0)
    installed=before/"bin/Branespace.exe";observer=before/"runtime/python.exe"
    frozen=read_selection(kit/"selected-application.json",2048)
    need(sha(installed)==frozen["launcher_sha256"] and sha(before/"bin/BranespaceService.exe")==frozen["service_sha256"])
    home=Path.home()/".branespace"
    need(not home.exists() or not (home/"config").exists())
    progress("direct_program_files",real_install=True,clean_instance=True)
    import importlib.util
    spec=importlib.util.spec_from_file_location("installed_wizard_witness",kit/"installed_wizard_witness.py")
    witness=importlib.util.module_from_spec(spec);spec.loader.exec_module(witness)
    with witness.watch(powershell) as observed:
        observe_direct_restarts(kit,installed,observer,observed)

def observe_direct_restarts(kit,installed,observer,observed):
    subprocess.Popen([str(installed)],cwd=installed.parent,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    expected=None;saw_stop=False;inspected=False;until=time.monotonic()+14*60
    while time.monotonic()<until:
        q=subprocess.run([str(observer),"-I","-B",str(kit/"observe_installed.py")],capture_output=True,timeout=25)
        if q.returncode==0:
            row=json.loads(q.stdout)
            if expected and row.get("installation")==expected["installation"] and row.get("live") is False:
                if not saw_stop:
                    progress("direct_wizard_observed",**observed.read())
                    progress("direct_stop_observed",settled=True)
                saw_stop=True
                if not inspected:
                    result=subprocess.run([str(observer),"-I","-B",str(kit/"probe_installed_onboarding.py")],capture_output=True,timeout=130)
                    need(result.returncode==0 and len(result.stdout)<2048)
                    checks=[json.loads(line) for line in result.stdout.splitlines()]
                    need([item["phase"] for item in checks]==["direct_onboarding","direct_preapproval"])
                    for item in checks:
                        name=item.pop("phase");progress(name,**item)
                    inspected=True
            if row.get("live") is True and row.get("paired") is True and row.get("sqlite") is True:
                if expected is None:
                    expected=row;progress("direct_shell",ordinal=1,healthy=True,paired=True,sqlite=True,checks=row["checks"])
                elif saw_stop and inspected and row["installation"]==expected["installation"] and row["origin"]==expected["origin"]:
                    progress("direct_shell",ordinal=2,healthy=True,paired=True,sqlite=True,checks=row["checks"])
                    progress("direct_restarted",same_installation=True,same_origin=True);return
        time.sleep(2)
    raise TimeoutError("The ordinary installed desktop did not complete its two observed starts")
if __name__=="__main__":
    import argparse
    par=argparse.ArgumentParser();par.add_argument("--kit",type=Path,required=True);par.add_argument("--receipt",type=Path,required=True);params=par.parse_args()
    try:
        content=params.receipt.read_bytes();need(len(content)<=32768)
        full=[json.loads(l) for l in content.splitlines() if l.strip()]
        destination=perform(params.kit,full)
        import importlib.util
        wspec=importlib.util.spec_from_file_location("local_test_model",params.kit/"windows_test_model.py")
        model=importlib.util.module_from_spec(wspec);wspec.loader.exec_module(model)
        with model.serving():install(params.kit,destination)
    except Exception as error:
        progress("failed",category=type(error).__name__)
        sys.exit(1)
