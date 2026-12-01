"""Run only after a real operator has signed in to a Windows 11 interactive desktop."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import sysconfig
import tempfile
import time
import winreg
from ctypes import wintypes

EDGE_PATH = "Microsoft/Edge/Application/msedge.exe"
PHASES = {"started","installed_core","core_host","launch","core_http","shell_http","launcher_observation","edge","browser_failed","restarted","complete","failed"}


def pe_machine(path):
    with path.open("rb") as data:
        if data.read(2)!=b"MZ": raise RuntimeError("Invalid executable")
        data.seek(60)
        offset=struct.unpack("<I",data.read(4))[0]
        if not 64<=offset<=65536: raise RuntimeError("Invalid executable header")
        data.seek(offset)
        if data.read(4)!=b"PE\0\0": raise RuntimeError("Invalid executable type")
        return struct.unpack("<H",data.read(2))[0]


RELEASE_PHASES={"installed_firmware","operator","edge_binary","core_host","started","installed_core","browser_observation","launch","core_http","shell_http","edge","restarted","complete"}
typed_release=[]
def public(result, serial):
    if serial and result["phase"] in RELEASE_PHASES:typed_release.append(result)
    content=json.dumps(result,sort_keys=True,separators=(",",":"))
    print(content,flush=True)
    if serial:
        # A one-way, allowlisted guest measurement channel. No login data enters it.
        with open(r"\\.\COM1","wb",buffering=0) as port:
            port.write(("BRANE-RD-GUEST-v1 "+content+"\r\n").encode("ascii"))


def os_facts():
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.GetCurrentProcess.restype=wintypes.HANDLE
    k.IsWow64Process2.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.WORD),ctypes.POINTER(wintypes.WORD)]
    k.IsWow64Process2.restype=wintypes.BOOL
    k.ProcessIdToSessionId.argtypes=[wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    k.ProcessIdToSessionId.restype=wintypes.BOOL
    pr,native,sid,firm=wintypes.WORD(),wintypes.WORD(),wintypes.DWORD(),wintypes.DWORD()
    if not k.IsWow64Process2(k.GetCurrentProcess(),ctypes.byref(pr),ctypes.byref(native)) or not k.ProcessIdToSessionId(os.getpid(),ctypes.byref(sid)) or not k.GetFirmwareType(ctypes.byref(firm)):
        raise ctypes.WinError(ctypes.get_last_error())
    admin=bool(ctypes.WinDLL("shell32").IsUserAnAdmin())
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as current:
        edition=winreg.QueryValueEx(current,"EditionID")[0]
        ubr=winreg.QueryValueEx(current,"UBR")[0]
    ver=sys.getwindowsversion()
    return {"product_type":ver.product_type,"build":ver.build,"ubr":ubr,"edition":edition,"process_machine":pr.value,"native_machine":native.value,"image_machine":pe_machine(Path(sys.executable)),"python_platform":sysconfig.get_platform(),"python_version":".".join(map(str,sys.version_info[:3])),"session":sid.value,"elevated":admin,"firmware_type":firm.value}

def has_administrators_group():
    class Group(ctypes.Structure):
        _fields_=[("sid",ctypes.c_void_p),("attributes",wintypes.DWORD)]
    class Groups(ctypes.Structure):
        _fields_=[("count",wintypes.DWORD),("groups",Group*1)]
    kernel=ctypes.WinDLL("kernel32",use_last_error=True);api=ctypes.WinDLL("advapi32",use_last_error=True)
    kernel.GetCurrentProcess.restype=wintypes.HANDLE
    api.OpenProcessToken.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.POINTER(wintypes.HANDLE)]
    api.GetTokenInformation.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    api.IsWellKnownSid.argtypes=[ctypes.c_void_p,ctypes.c_int]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    token=wintypes.HANDLE()
    if not api.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(token)):raise ctypes.WinError(ctypes.get_last_error())
    try:
        size=wintypes.DWORD()
        api.GetTokenInformation(token,2,None,0,ctypes.byref(size))
        if not Groups.groups.offset<=size.value<=1024**2:raise ValueError("Windows token group facts unavailable")
        raw=ctypes.create_string_buffer(size.value)
        if not api.GetTokenInformation(token,2,raw,len(raw),ctypes.byref(size)):raise ctypes.WinError(ctypes.get_last_error())
        count=wintypes.DWORD.from_buffer(raw).value;offset=Groups.groups.offset
        if offset+ctypes.sizeof(Group)*count>size.value:raise ValueError("Invalid Windows group observation")
        array=(Group*count).from_buffer(raw,offset)
        return any(bool(api.IsWellKnownSid(item.sid,26)) for item in array)
    finally:kernel.CloseHandle(token)


def edge_info(browser):
    env={**os.environ,"BRANE_PRIVATE_EDGE_IMAGE":str(browser)}
    code="$ErrorActionPreference='Stop';$p=$env:BRANE_PRIVATE_EDGE_IMAGE;$s=Get-AuthenticodeSignature -LiteralPath $p;$f=[Diagnostics.FileVersionInfo]::GetVersionInfo($p);@{version=$f.ProductVersion;valid=($s.Status -eq 'Valid');microsoft=($s.SignerCertificate.Subject -match 'O=Microsoft Corporation');sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToLowerInvariant()}|ConvertTo-Json -Compress"
    result=subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),"-NoProfile","-NonInteractive","-Command",code],env=env,capture_output=True,check=True,timeout=90)
    value=json.loads(result.stdout)
    if set(value)!={"version","valid","microsoft","sha256"} or not value["valid"] or not value["microsoft"]:
        raise RuntimeError("Edge did not pass native Microsoft Authenticode verification")
    return {**value,"image_machine":pe_machine(browser)}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--kit",type=Path,required=True)
    p.add_argument("--emulated-local-check",action="store_true")
    p.add_argument("--serial",action="store_true")
    args=p.parse_args()
    kit=args.kit.resolve(strict=True)
    if args.serial and args.emulated_local_check:
        raise RuntimeError("The remote runner requires the genuine native client")
    facts=os_facts()
    if args.serial:
        if os.environ.get("USERNAME","").casefold() in {"defaultuser0","defaultaccount","wdagutilityaccount","system"}:
            return 0
        desktop=ctypes.WinDLL("user32").GetShellWindow
        desktop.restype=wintypes.HWND
        for _ in range(60):
            if desktop(): break
            time.sleep(2)
        else:
            public({"phase":"awaiting_operator","task_user_mode":"desktop_not_ready"},True)
            return 0
    expected=0xAA64 if args.emulated_local_check else 0x8664
    if facts["product_type"]!=1 or facts["build"]<22000 or facts["native_machine"]!=expected or facts["image_machine"]!=0x8664 or facts["python_platform"]!="win-amd64" or facts["python_version"]!="3.14.8" or facts["elevated"] or not facts["session"]:
        raise RuntimeError("Incorrect Windows client or noninteractive/elevated token")
    if args.serial and (facts["firmware_type"]!=2 or facts["edition"].casefold()!="enterpriseeval"):
        raise RuntimeError("The hosted trial requires Windows Enterprise Evaluation with UEFI")
    if args.serial and has_administrators_group():
        public({"phase":"ordinary_account_review","admin_group_present":True,"standard_required":True},True)
        return 0
    if args.serial:
        initial=Path(sys.executable).resolve().parent.parent/"firmware-receipt.json"
        earlier=json.loads(initial.read_bytes())
        if earlier.get("phase")!="installed_firmware" or earlier.get("build")!=facts["build"] or earlier.get("product_type")!=facts["product_type"]:
            raise RuntimeError("Firmware receipt differs from the installed Windows client")
        typed_release.append(earlier)
    public({"phase":"operator",**facts,"emulated":args.emulated_local_check},args.serial)
    locations=[Path(os.environ[v])/EDGE_PATH for v in ("ProgramFiles(x86)","ProgramFiles") if v in os.environ]
    browser=next(n for n in locations if n.is_file())
    edge=edge_info(browser)
    if not args.emulated_local_check and edge["image_machine"]!=0x8664:
        raise RuntimeError("Edge is not native x64")
    public({"phase":"edge_binary",**edge},args.serial)
    config=json.loads((kit/"inputs.json").read_bytes())
    if args.serial:
        # Import only the tested, hashed helper on the read-only kit through a
        # file-based loader because the operator runs Python in isolated mode.
        import importlib.util
        helper=kit/"browser_features.py"
        if hashlib.sha256(helper.read_bytes()).hexdigest()!=config["kit_files"]["browser_features.py"]:
            raise RuntimeError("The reviewed Edge driver source check differs")
        spec=importlib.util.spec_from_file_location("browser_features",helper)
        mod=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        try:
            for record in mod.collect(kit,browser,edge["version"]):
                public(record,True)
        except (OSError,subprocess.SubprocessError,ValueError,RuntimeError) as error:
            public({"phase":"browser_observation_unavailable","category":type(error).__name__},True)
    path=kit/"installed_client.py"
    if hashlib.sha256(path.read_bytes()).hexdigest()!=config["kit_files"]["installed_client.py"]:
        raise RuntimeError("Selected first-run script differs")
    command=[sys.executable,"-I","-B",str(path),"--kit",str(kit),"--browser",str(browser)]
    work=None
    if args.serial:
        work=Path(tempfile.mkdtemp(prefix="brn-win11-installed-")).resolve()
        command.extend(["--work",str(work)])
    if args.emulated_local_check: command.append("--headless")
    with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True) as worker:
        for line in worker.stdout:
            row=json.loads(line)
            if not isinstance(row,dict) or row.get("phase") not in PHASES:
                raise RuntimeError("Unexpected child measurement")
            public(row,args.serial)
        exitcode=worker.wait()
    if exitcode or not args.serial:return exitcode
    import importlib.util
    helper=kit/"desktop_session.py"
    if hashlib.sha256(helper.read_bytes()).hexdigest()!=config["kit_files"]["desktop_session.py"]:raise ValueError("Desktop collector selection changed")
    record=work/"qualified-native-input.jsonl"
    with record.open("x",encoding="utf8") as all:
        for row in typed_release:all.write(json.dumps(row,sort_keys=True,separators=(",",":"))+"\n")
    python=work/"env/Scripts/python.exe"
    native=subprocess.run([str(python),"-I","-B",str(helper),"--kit",str(kit),"--receipt",str(record)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=52*60)
    if native.returncode:raise RuntimeError("Native desktop check did not complete")
    return 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception as error:
        public({"phase":"failed","category":type(error).__name__}, "--serial" in sys.argv)
        sys.exit(1)
