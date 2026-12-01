"""Exercise Microsoft's supported prerequisite in the disposable evaluation without embedding it."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler,ProxyHandler,Request,build_opener

UPSTREAM="https://aka.ms/vc14/vc_redist.x64.exe"
ALLOW={"aka.ms","go.microsoft.com","download.microsoft.com","download.visualstudio.microsoft.com"}
SHA="9c02c9ed120f671b900e6b9471d890e3b2414117a7e53f4ae2e855466fa2b7c9"

class Microsoft(HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,hdr,url):
        coordinate=urlsplit(url)
        if coordinate.scheme!="https" or coordinate.hostname not in ALLOW or coordinate.username or coordinate.password:
            raise ValueError("Microsoft prerequisite redirected outside the reviewed acquisition")
        return super().redirect_request(request,fp,code,msg,hdr,url)

def check(folder,emit):
    system=Path(os.environ["SystemRoot"])/"System32"/"MSVCP140.dll"
    def available():
        if not system.is_file():return False
        try:ctypes.WinDLL(str(system),winmode=0x800)
        except OSError:return False
        return True
    before=available()
    if before:
        emit("native_runtime_prerequisite",initially_present=True,active=True,installed_for_evaluation=False)
        return
    installer=folder/"vc_redist.x64.exe"
    h=hashlib.sha256();count=0
    read=build_opener(ProxyHandler({}),Microsoft())
    with read.open(Request(UPSTREAM,headers={"User-Agent":"Branespace private Windows test"}),timeout=45) as res, installer.open("xb") as out:
        if urlsplit(res.url).hostname not in ("download.visualstudio.microsoft.com","download.microsoft.com"):raise ValueError("Unknown Microsoft vendor")
        while blob:=res.read(1024**2):
            count+=len(blob)
            if count>60*1024**2:raise ValueError("Unexpected Microsoft installer size")
            out.write(blob);h.update(blob)
    if h.hexdigest()!=SHA:raise ValueError("Selected Microsoft installer changed")
    ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    env={**os.environ,"BRANE_MSFT_SELECTED":str(installer)}
    auth="$ErrorActionPreference='Stop';$s=Get-AuthenticodeSignature -LiteralPath $env:BRANE_MSFT_SELECTED;if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation(?:,|$)' -or $s.SignerCertificate.Issuer -notmatch 'Microsoft.*Code Signing'){exit 3}"
    res=subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",auth],env=env,capture_output=True,timeout=60)
    if res.returncode:raise RuntimeError("Valid Microsoft Authenticode signature required")
    emit("microsoft_runtime_review",available=True)
    # Standard vendor UI will request the actual operator's elevation/terms.
    cmd="$ErrorActionPreference='Stop';$p=Start-Process -FilePath $env:BRANE_MSFT_SELECTED -ArgumentList @('/install','/norestart') -Verb RunAs -PassThru;$p.WaitForExit();exit $p.ExitCode"
    res=subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",cmd],env=env,capture_output=True,timeout=300)
    if res.returncode not in (0,3010) or not available():raise RuntimeError("The selected Microsoft prerequisite did not become available")
    emit("native_runtime_prerequisite",initially_present=False,active=True,installed_for_evaluation=True)
