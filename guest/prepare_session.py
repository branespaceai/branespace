"""Observe installed firmware and arm only a least-privileged real user logon task."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import winreg
import xml.etree.ElementTree as ET

def serial(value):
    with open(r"\\.\COM1","wb",buffering=0) as port:
        port.write(("BRANE-RD-GUEST-v1 "+json.dumps(value,separators=(",",":"))+"\r\n").encode("ascii"))


def main():
    kit=Path(__file__).resolve().parent
    home=Path(sys.executable).resolve().parent.parent
    if home!=Path(os.environ["ProgramData"])/"Branespace-RD-Win11" or not (kit/"operator_session.py").is_file():
        raise RuntimeError("Unexpected private setup root")
    command="$ErrorActionPreference='Stop';$t=Get-Tpm;$w=Get-CimInstance -Namespace 'root/CIMV2/Security/MicrosoftTpm' -ClassName 'Win32_Tpm';@{secure_boot=[bool](Confirm-SecureBootUEFI);tpm_present=[bool]$t.TpmPresent;tpm_enabled=[bool]$t.TpmEnabled;tpm_spec=[string]$w.SpecVersion}|ConvertTo-Json -Compress"
    ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    deadline=time.monotonic()+100
    while time.monotonic()<deadline:
        result=subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",command],capture_output=True,timeout=30)
        if result.returncode==0:
            facts=json.loads(result.stdout)
            if set(facts)=={"secure_boot","tpm_present","tpm_enabled","tpm_spec"} and facts["secure_boot"] and facts["tpm_present"] and facts["tpm_enabled"] and facts["tpm_spec"].split(",")[0].strip()=="2.0":
                break
        time.sleep(4)
    else:
        raise RuntimeError("Windows did not verify Secure Boot and TPM 2.0")
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as registry:
        facts["os_edition"]=winreg.QueryValueEx(registry,"EditionID")[0]
    facts.update({"phase":"installed_firmware","build":sys.getwindowsversion().build,"product_type":sys.getwindowsversion().product_type})
    if facts["os_edition"].casefold()!="enterpriseeval" or facts["product_type"]!=1 or facts["build"]!=26300:
        raise RuntimeError("System did not load the expected independent evaluation")
    with (home/"firmware-receipt.json").open("x",encoding="utf8") as initial:
        json.dump(facts,initial,sort_keys=True)
    serial(facts)
    ns="http://schemas.microsoft.com/windows/2004/02/mit/task"
    ET.register_namespace("",ns)
    def node(parent,name,text=None,**params):
        x=ET.SubElement(parent,"{"+ns+"}"+name,params)
        x.text=text
        return x
    root=ET.Element("{"+ns+"}Task",version="1.3")
    triggers=node(root,"Triggers");trigger=node(triggers,"LogonTrigger");node(trigger,"Enabled","true");node(trigger,"Delay","PT20S")
    principals=node(root,"Principals");principal=node(principals,"Principal",id="Operator");node(principal,"GroupId","S-1-5-32-545");node(principal,"RunLevel","LeastPrivilege")
    settings=node(root,"Settings");node(settings,"MultipleInstancesPolicy","IgnoreNew");node(settings,"DisallowStartIfOnBatteries","false");node(settings,"StopIfGoingOnBatteries","false");node(settings,"ExecutionTimeLimit","PT65M")
    actions=node(root,"Actions",Context="Operator");action=node(actions,"Exec");node(action,"Command",sys.executable)
    node(action,"Arguments",subprocess.list2cmdline(["-I","-B",str(kit/"operator_session.py"),"--kit",str(kit),"--serial"]))
    xml=home/"run-after-sign-in.xml"
    with xml.open("xb") as dest:
        ET.ElementTree(root).write(dest,encoding="utf-16",xml_declaration=True)
    schtasks=Path(os.environ["SystemRoot"])/"System32/schtasks.exe"
    subprocess.run([str(schtasks),"/Create","/TN","Branespace-Win11-RD-first-run","/XML",str(xml)],check=True,capture_output=True,timeout=20)
    serial({"phase":"awaiting_operator","task_user_mode":"least_privilege"})


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        serial({"phase":"failed","category":"firmware_or_task_"+type(error).__name__})
        sys.exit(1)
