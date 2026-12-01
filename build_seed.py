"""Read the genuine ISO's edition and build the separate unattended configuration/data disk."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from urllib.request import Request,urlopen
from urllib.parse import urlsplit


ROOT=Path(__file__).resolve().parent
WORK=Path(os.environ["RUNNER_TEMP"])/"branespace-windows11-ephemeral"
KIT=ROOT/"guest"
ISO_URL="https://go.microsoft.com/fwlink/?LinkId=2382600&clcid=0x409&culture=en-us&country=us"
ISO_SHA="bc3f24086ebadc94489066b5ad78089e2cf5c3491e90e790bb81a2b199c10e38"
ISO_BYTES=8225329152
NIC_INF="/Windows/System32/DriverStore/FileRepository/nete1g3e.inf_amd64_1bcc7029f170b19a/nete1g3e.inf"
NIC_SHA256="f70f7f313600e817f197b10c81346a00473a897d324cd07df7eeabe0dd75e2e9"


def verify_network_driver(image,index,extractor="wimlib-imagex"):
    """Verify the original vendor's inbox AMD64 driver for the exact virtual PCI device."""
    contents=subprocess.check_output([extractor,"extract",str(image),str(index),NIC_INF,"--no-globs","--to-stdout"])
    if len(contents)!=99624 or hashlib.sha256(contents).hexdigest()!=NIC_SHA256:
        raise RuntimeError("The x64 inbox network driver differs from the selected installation media")
    text=contents.decode("utf-16")
    section=""
    for line in text.splitlines():
        line=line.partition(";")[0].strip().upper()
        if line.startswith("["):
            section=line
        if section=="[INTEL.NTAMD64]" and line.partition("=")[0].strip()=="%E100EGEN.DEVICEDESC%":
            fields=[field.strip() for field in line.partition("=")[2].split(",")]
            if fields==["E100E","",r"PCI\VEN_8086&DEV_100E"]:
                return {"model":"e1000","pci_vendor":0x8086,"pci_device":0x100e,"inbox_inf_sha256":NIC_SHA256}
    raise RuntimeError("The x64 inbox network driver has no generic match for the selected Ethernet controller")


def fetch(url,filename,digest,maximum,end_hosts,exact_size=None):
    if filename.exists(): raise RuntimeError("Fresh input path required")
    count=0; sha=hashlib.sha256()
    with urlopen(Request(url),timeout=45) as res,filename.open("xb") as out:
        endpoint=urlsplit(res.geturl())
        if endpoint.scheme!="https" or endpoint.hostname not in end_hosts: raise RuntimeError("Unexpected distribution endpoint")
        while chunk:=res.read(1024**2):
            count+=len(chunk)
            if count>maximum: raise RuntimeError("Input size limit exceeded")
            sha.update(chunk);out.write(chunk)
    if sha.hexdigest()!=digest or (exact_size and count!=exact_size): raise RuntimeError("Input digest or size differs from the selected coordinate")
    return count


def choose_image(path):
    mount=WORK/"media-info"
    mount.mkdir()
    subprocess.run(["sudo","-n","mount","-o","loop,ro,nosuid,nodev,noexec",str(path),str(mount)],check=True)
    try:
        images=[p for p in (mount/"sources/install.wim",mount/"sources/install.esd") if p.is_file()]
        if len(images)!=1: raise RuntimeError("Microsoft install image is ambiguous")
        xml=subprocess.check_output(["wimlib-imagex","info",str(images[0]),"--xml"])
        found=[]
        for row in ET.fromstring(xml).findall("IMAGE"):
            if row.findtext("WINDOWS/EDITIONID","").casefold()=="enterpriseeval" and row.findtext("WINDOWS/ARCH")=="9" and row.findtext("WINDOWS/VERSION/BUILD")=="26300":
                found.append(int(row.attrib["INDEX"]))
        if len(found)!=1: raise RuntimeError("Cannot select exactly one Microsoft Enterprise Evaluation x64 image")
        nic=verify_network_driver(images[0],found[0])
        with (WORK/"verified-network.json").open("x",encoding="ascii") as f:
            json.dump(nic,f,sort_keys=True)
        selected=json.loads((KIT/"inbox-edge-driver.json").read_bytes())
        browser=subprocess.check_output(["wimlib-imagex","extract",str(images[0]),str(found[0]),
            "/Program Files (x86)/Microsoft/Edge/Application/msedge.exe","--no-globs","--to-stdout"])
        if len(browser)!=5365576 or hashlib.sha256(browser).hexdigest()!=selected["edge_sha256"]:
            raise RuntimeError("The Microsoft inbox Edge program differs from the reviewed Windows source")
        return found[0]
    finally:
        subprocess.run(["sudo","-n","umount",str(mount)],check=True)


def render(index):
    return f'''<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage><UILanguage>en-US</UILanguage></SetupUILanguage>
      <InputLocale>en-US</InputLocale><SystemLocale>en-US</SystemLocale><UILanguage>en-US</UILanguage><UserLocale>en-US</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>
        <CreatePartitions>
          <CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>300</Size></CreatePartition>
          <CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>
          <CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
        </CreatePartitions>
        <ModifyPartitions>
          <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
          <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Letter>C</Letter><Label>Windows</Label></ModifyPartition>
        </ModifyPartitions></Disk><WillShowUI>OnError</WillShowUI></DiskConfiguration>
      <ImageInstall><OSImage><InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>{index}</Value></MetaData></InstallFrom><InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo><WillShowUI>OnError</WillShowUI></OSImage></ImageInstall>
      <UserData><AcceptEula>true</AcceptEula></UserData>
    </component>
  </settings>
  <settings pass="specialize">
    <component name="Microsoft-Windows-Deployment" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <RunSynchronous><RunSynchronousCommand wcm:action="add"><Order>1</Order><Description>Prepare the signed-in user's Windows test and report firmware</Description>
        <Path>cmd.exe /d /c for %D in (D E F G H I J K L M N O P Q R S T U V W X Y Z) do if exist %D:\\BRANERD.TAG call %D:\\seed.cmd</Path>
      </RunSynchronousCommand></RunSynchronous>
    </component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <InputLocale>en-US</InputLocale><SystemLocale>en-US</SystemLocale><UILanguage>en-US</UILanguage><UserLocale>en-US</UserLocale>
    </component>
  </settings>
</unattend>
'''


if __name__=="__main__":
    if not (WORK/"console/ephemeral-host.pub").is_file() or (WORK/"guest-inputs.iso").exists():
        raise RuntimeError("A fresh single-run private workspace is required")
    if shutil.disk_usage(WORK).free<43*2**30: raise SystemExit("Insufficient physical room before media download")
    config=json.loads((KIT/"inputs.json").read_bytes())
    iso=WORK/"microsoft-evaluation.iso"
    fetch(ISO_URL,iso,ISO_SHA,ISO_BYTES,{"software-static.download.prss.microsoft.com"},ISO_BYTES)
    index=choose_image(iso)
    startup=WORK/"seed"
    shutil.copytree(KIT,startup/"guest")
    # The optional first-browser driver comes from Microsoft for this ephemeral guest.
    driver_record=KIT/"inbox-edge-driver.json"
    if hashlib.sha256(driver_record.read_bytes()).hexdigest()!=config["kit_files"][driver_record.name]:
        raise RuntimeError("The reviewed browser driver coordinate changed")
    driver=json.loads(driver_record.read_bytes())
    fetch(driver["source"],startup/"guest/inbox-edge-driver.zip",driver["archive_sha256"],64*2**20,{"msedgedriver.microsoft.com"},driver["archive_bytes"])
    fetch(config["node_url"],startup/"guest/node-win-x64.zip",config["node_sha256"],128*2**20,{"nodejs.org"})
    fetch(config["python_url"],startup/"guest/python-win-x64.zip",config["python_sha256"],64*2**20,{"www.python.org","python.org"})
    relay=json.loads((ROOT/"relay-coordinate.json").read_bytes())
    fetch(relay["source"],WORK/"devtunnel",relay["sha256"],128*2**20,set(relay["allowed_final_hosts"]),relay["bytes"])
    (WORK/"devtunnel").chmod(0o700)
    (startup/"seed.cmd").write_bytes((ROOT/"seed.cmd").read_bytes().replace(b"\r\n",b"\n").replace(b"\n",b"\r\n"))
    (startup/"BRANERD.TAG").write_text("Branespace private Windows 11 client check\n")
    xml=render(index)
    ET.fromstring(xml)
    (startup/"Autounattend.xml").write_text(xml,encoding="utf-8")
    subprocess.run(["xorriso","-as","mkisofs","-quiet","-iso-level","3","-J","-joliet-long","-r","-V","BRANERD","-o",str(WORK/"guest-inputs.iso"),str(startup)],check=True)
    shutil.rmtree(startup)
    print(json.dumps({"phase":"verified_microsoft_media","sha256":ISO_SHA,"bytes":ISO_BYTES,"wim_index":index,"arch":"x64","edition":"EnterpriseEval","build":26300,"free_bytes":shutil.disk_usage(WORK).free}),flush=True)
