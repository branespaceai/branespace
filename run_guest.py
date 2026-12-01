"""Host one finite Microsoft evaluation on the attested private Actions runner."""
from contextlib import ExitStack
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import subprocess
import threading
import time


SOURCE=Path(__file__).resolve().parent
WORK=Path(os.environ["RUNNER_TEMP"])/"branespace-windows11-ephemeral"
def read_module(name):
    spec=importlib.util.spec_from_file_location(name,SOURCE/(name+".py"));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
check=read_module("public_receipt").check
capture=read_module("desktop_witness").capture
recipe=read_module("recipe_exchange")
returns=read_module("return_packages")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try: process.wait(7)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(7)


def wait_unix(path, process):
    until=time.monotonic()+15
    while time.monotonic()<until:
        if process.poll() is not None: raise RuntimeError("A required private guest process exited during startup")
        if path.is_socket(): return
        time.sleep(.05)
    raise RuntimeError("An expected private Unix socket did not appear")


class Monitor:
    def __init__(self,path):
        self.conn=socket.socket(socket.AF_UNIX)
        self.conn.settimeout(8)
        self.conn.connect(str(path))
        self.stream=self.conn.makefile("rwb",buffering=0)
        if "QMP" not in self.read(): raise RuntimeError("Missing private QEMU greeting")
        self.sequence=0
        self.call("qmp_capabilities")

    def read(self):
        line=self.stream.readline(65537)
        if not line or len(line)>65536: raise RuntimeError("Unexpected native hardware reply")
        return json.loads(line)

    def call(self,command,**arguments):
        self.sequence+=1
        self.stream.write(json.dumps({"execute":command,"arguments":arguments,"id":self.sequence}).encode()+b"\n")
        while True:
            msg=self.read()
            if msg.get("id")==self.sequence:
                if "error" in msg: raise RuntimeError("QEMU rejected the selected "+command+" operation")
                return msg["return"]

    def close(self):
        self.stream.close();self.conn.close()


def serial_input(conn, events):
    # Firmware and the Windows console can produce unrelated lines. Never log them.
    with conn.makefile("rb") as f:
        while chunk:=f.readline(16385):
            if len(chunk)>16384:
                while chunk and not chunk.endswith(b"\n"): chunk=f.readline(16385)
                continue
            for mark,kind in ((b"BRANE-RD-GUEST-v1 ","fact"),(b"BRANE-RD-PRODUCT-v1 ","product"),(b"BRANE-RD-RECIPE-v1 ","recipe")):
                if chunk.startswith(mark) and chunk.endswith(b"\n"):
                    try: obj=json.loads(chunk[len(mark):])
                    except (ValueError,UnicodeError): continue
                    events.put((kind,obj),timeout=10)
                    break


def controller():
    if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("RUNNER_ENVIRONMENT")!="github-hosted"
       or os.getenv("GITHUB_REPOSITORY")!="branespaceai/branespace" or os.getenv("GITHUB_REF")!="refs/heads/codex/rd-windows11-client-x64-install-20261130"
       or os.environ.get("GITHUB_RUN_ATTEMPT")!="1" or os.getuid()==0):
        raise RuntimeError("This is not the approved private, first-attempt hosted run")
    os.umask(0o077)
    token=os.environ.pop("BRANE_CONSOLE_HOST_TOKEN","")
    if not 30<=len(token)<=16384 or "\n" in token or "\r" in token or not token.isascii():
        raise RuntimeError("Missing single-use tunnel host authorization")
    ports=json.loads((SOURCE/"relay-coordinate.json").read_bytes())
    tunnel=json.loads((SOURCE/"selected-tunnel.json").read_bytes())["id"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{3,58}(?:\.[a-z0-9-]{2,20})?",tunnel):
        raise RuntimeError("Unexpected selected private tunnel ID")
    work=WORK.resolve(strict=True)
    receipt=work/"native-client-receipt.jsonl"
    setup=work/"microsoft-evaluation.iso"
    seed=work/"guest-inputs.iso"
    nic=json.loads((work/"verified-network.json").read_bytes())
    if nic!={"model":"e1000","pci_vendor":0x8086,"pci_device":0x100e,"inbox_inf_sha256":"f70f7f313600e817f197b10c81346a00473a897d324cd07df7eeabe0dd75e2e9"}:
        raise RuntimeError("The original x64 image has no verified matching inbox network driver")
    for source in (setup,seed,work/"devtunnel",work/"console/sshd.conf"):
        if not source.is_file() or source.is_symlink(): raise RuntimeError("A selected runtime input was unavailable")
    state=work/"tpm";state.mkdir(mode=0o700)
    tpm_sock=work/"tpm.sock";qmp=work/"qmp.sock";serial=work/"com1.sock"
    code=Path("/usr/share/OVMF/OVMF_CODE_4M.ms.fd")
    keys=Path("/usr/share/OVMF/OVMF_VARS_4M.ms.fd")
    contents=keys.read_bytes()
    profiles=[json.loads(f.read_bytes()) for f in Path("/usr/share/qemu/firmware").glob("*.json")]
    trusted=any({"secure-boot","enrolled-keys"}<=set(p.get("features",[]))
                and Path(p.get("mapping",{}).get("executable",{}).get("filename","")).resolve()==code.resolve()
                and Path(p.get("mapping",{}).get("nvram-template",{}).get("filename","")).resolve()==keys.resolve()
                for p in profiles)
    if not trusted or b"Windows UEFI CA 2023" not in contents: raise RuntimeError("Expected Ubuntu Microsoft-keyed Secure Boot firmware")
    nvram=work/"guest-nvram.fd";shutil.copyfile(keys,nvram)
    disk=work/"guest.qcow2"
    subprocess.run(["qemu-img","create","-q","-f","qcow2",str(disk),"80G"],check=True)

    returns.make_image(work/"return.fat")
    selected=json.loads((SOURCE/"selected-application.json").read_bytes())
    owners_ready=work/"verified-owner-package-inventory.json"
    def finish_packages():
        # ExitStack calls this only after its owned QEMU process has stopped.
        if owners_ready.is_file() or (work/"returned-packages").exists():
            return
        report=returns.collect(work,selected)
        if report: print(json.dumps({"phase":"returned_owner_packages","owners":report},sort_keys=True),flush=True)
    with receipt.open("x",encoding="utf8",buffering=1) as log,ExitStack() as cleanup:
        cleanup.callback(finish_packages)
        def record(item):
            line=json.dumps(item,separators=(",",":"),sort_keys=True)
            log.write(line+"\n")
            print(line,flush=True)
        processes=[]
        def child(command,**flags):
            p=subprocess.Popen(command,stdin=flags.pop("stdin",subprocess.DEVNULL),
                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**flags)
            cleanup.callback(stop,p);processes.append(p);return p
        ssh=child(["sudo","-n","/usr/sbin/sshd","-D","-e","-f",str(work/"console/sshd.conf")])
        web=child(["websockify","--web=/usr/share/novnc",f"127.0.0.1:{ports['novnc_port']}",f"127.0.0.1:{ports['vnc_port']}"])
        relay=child([str(work/"devtunnel"),"host",tunnel,"--access-token","-"],stdin=subprocess.PIPE)
        relay.stdin.write(token.encode("ascii")+b"\n");relay.stdin.close();del token
        tpm=child(["swtpm","socket","--tpm2","--tpmstate","dir="+str(state),"--ctrl","type=unixio,path="+str(tpm_sock),"--flags","not-need-init"])
        wait_unix(tpm_sock,tpm)
        args=["qemu-system-x86_64","-machine","q35,smm=on","-accel","kvm","-cpu","host","-smp","2","-m","4096",
              "-device","qemu-xhci,id=returnbus",*returns.block_options(work/"return.fat"),
              "-display","none","-vnc","127.0.0.1:"+str(ports["vnc_port"]-5900),"-monitor","none","-boot","order=c,once=d,menu=off",
              "-nic","user,model="+nic["model"]+",ipv6=off","-global","driver=cfi.pflash01,property=secure,value=on",
              "-drive","if=pflash,unit=0,format=raw,readonly=on,file="+str(code),"-drive","if=pflash,unit=1,format=raw,file="+str(nvram),
              "-drive","if=none,id=blkmain,format=qcow2,discard=unmap,file="+str(disk),
              "-device","ide-hd,id=windisk,drive=blkmain,bus=ide.0",
              "-drive","if=none,media=cdrom,id=blkinstall,format=raw,readonly=on,file="+str(setup),
              "-device","ide-cd,id=installcd,drive=blkinstall,bus=ide.1",
              "-drive","if=none,media=cdrom,id=blkseed,format=raw,readonly=on,file="+str(seed),
              "-device","ide-cd,id=seedcd,drive=blkseed,bus=ide.2",
              "-chardev","socket,id=chrtpm,path="+str(tpm_sock),"-tpmdev","emulator,id=tpm0,chardev=chrtpm","-device","tpm-crb,tpmdev=tpm0",
              "-chardev","socket,id=measurements,path="+str(serial)+",server=on,wait=off","-serial","chardev:measurements",
              "-qmp","unix:"+str(qmp)+",server=on,wait=off"]
        media=("prepared","release","catalog")
        for idx,who in enumerate(media,start=3):
            args+=["-drive","if=none,media=cdrom,id=blk"+who,"-device",f"ide-cd,id={who}cd,drive=blk{who},bus=ide.{idx}"]
        machine=child(args)
        for target in (qmp,serial): wait_unix(target,machine)
        monitor=Monitor(qmp);cleanup.callback(monitor.close)
        network=[device for bus in monitor.call("query-pci") for device in bus["devices"]
                 if device.get("id",{}).get("vendor")==nic["pci_vendor"] and device.get("id",{}).get("device")==nic["pci_device"]]
        if len(network)!=1:
            raise RuntimeError("The exposed Ethernet hardware differs from the inbox driver")
        record({"phase":"inbox_network",**nic})
        feed=socket.socket(socket.AF_UNIX);feed.connect(str(serial));cleanup.callback(feed.close)
        events=queue.Queue(64)
        threading.Thread(target=serial_input,args=(feed,events),daemon=True).start()
        hardware={"kvm":monitor.call("query-kvm")["enabled"],"vcpus":len(monitor.call("query-cpus-fast")),
                  "memory":monitor.call("query-memory-size-summary")["base-memory"],
                  "tpm":monitor.call("query-tpm")[0]["model"],"disk_gib":80,"ms_uefi_2023":trusted}
        if hardware!={"kvm":True,"vcpus":2,"memory":4*2**30,"tpm":"tpm-crb","disk_gib":80,"ms_uefi_2023":True}:
            raise RuntimeError("Guest hardware differs from the measured x64 baseline")
        record({"phase":"guest_started",**hardware})
        start=time.monotonic()
        dispatch_epoch=int((Path(os.environ["RUNNER_TEMP"])/"branespace-win11-job-start").read_text())
        wall_budget=min(82*60,87*60-(time.time()-dispatch_epoch))
        if wall_budget<25*60: raise RuntimeError("Too little time remains for the actual installed client")
        pressed=set(); logs=0;done=set();mounted=set()
        req=False
        while time.monotonic()-start<wall_budget:
            age=int(time.monotonic()-start)
            if any(p.poll() is not None for p in processes): raise RuntimeError("A required isolated process stopped")
            # Only during the firmware's original DVD boot. No operator OOBE inputs follow.
            if 2<=age<=10 and age not in pressed:
                monitor.call("send-key",keys=[{"type":"qcode","data":"spc"}],**{"hold-time":45});pressed.add(age)
            free=shutil.disk_usage(work).free
            if free<2*2**30: raise RuntimeError("Physical host margin is exhausted")
            if age//60>=logs:
                record({"phase":"guest_progress","minutes":age//60,"free_gib":free//2**30});logs=age//60+1
            for who in media:
                image=work/"media"/(who+".iso")
                if who in mounted or not image.is_file(): continue
                monitor.call("blockdev-change-medium",id=who+"cd",filename=str(image),format="raw",**{"read-only-mode":"read-only"})
                (work/"media"/(who+".mounted")).touch(exist_ok=False)
                mounted.add(who);record({"phase":"media_attached","role":who})
            if (work/"operator-finished").exists():
                req=True;break
            try: kind,item=events.get(timeout=.4)
            except queue.Empty: continue
            if kind=="product":
                rec=capture(item,work/"evidence");record({"phase":"native_product_record",**rec});done.add(rec["role"])
                if {"direct-payload.json","chocolatey-payload.json"}<=done and not owners_ready.is_file():
                    # The ordinary guest emitted each manifest only after fsync/close of its immutable files.
                    returns.detach(monitor)
                    if any(fd.resolve()==work/"return.fat" for fd in Path("/proc",str(machine.pid),"fd").iterdir()):
                        raise RuntimeError("The guest still holds its application handoff image")
                    owners=returns.collect(work,selected)
                    if set(owners)!={"direct","chocolatey"}:
                        raise RuntimeError("The full selected owner pair is unavailable")
                    draft=work/"verified-owner-package-inventory.new"
                    with draft.open("x") as stream:json.dump(owners,stream,sort_keys=True)
                    draft.replace(owners_ready)
                    record({"phase":"owner_packages_ready","owners":owners})
                continue
            if kind=="recipe":
                if "chocolatey-payload.json" not in done:raise ValueError("Unexpected recipe stage")
                ready=recipe.accept_chunk(item,work/"evidence")
                if ready:record({"phase":"chocolatey_recipe_created",**ready})
                continue
            row=check(item);phase=row["phase"];done.add(phase);record(row)
            guestlog=work/"evidence/guest-native.jsonl"
            eligible={"installed_firmware","operator","edge_binary","core_host","started","installed_core","browser_observation","launch","core_http","shell_http","edge","restarted","complete"}
            if phase not in eligible:pass
            elif not guestlog.exists() or guestlog.stat().st_size<32768:
                with guestlog.open("a",encoding="utf8") as typed:
                    typed.write(json.dumps(row,sort_keys=True,separators=(",",":"))+"\n")
            else:
                raise RuntimeError("Typed guest receipts exceeded their fixed upper bound")
            if phase=="browser_observation":
                body={k:v for k,v in row.items() if k!="phase"}
                target=work/"evidence/edge-observation.json"
                with target.open("x",encoding="utf-8") as out: json.dump(body,out,sort_keys=True,indent=2);out.write("\n")
            if phase=="installed_firmware" and setup.exists():
                monitor.call("eject",id="installcd",force=True)
                if any(b.get("device")=="blkinstall" and "inserted" in b for b in monitor.call("query-block")):
                    raise RuntimeError("Original ISO is still inserted")
                if any(p.resolve()==setup for p in Path("/proc",str(machine.pid),"fd").iterdir()):
                    raise RuntimeError("QEMU retained the original ISO after ejection")
                setup.unlink();record({"phase":"microsoft_media_released"})
                monitor.call("device_add",driver="usb-storage",id="bounded_return",bus="returnbus.0",drive="return-node",removable=True)
            if phase=="failed" and "operator" not in done:
                raise RuntimeError("The guest could not prepare its ordinary interactive test")
        record({"phase":"attempt_closing","operator_closed":req,"measured_seconds":int(time.monotonic()-start),
                "wheel_shell_restarted":"restarted" in done,"desktop_inputs":"desktop-inputs.json" in done,"direct_payload":"direct-payload.json" in done,"chocolatey_payload":"chocolatey-payload.json" in done})
        if not req:
            raise RuntimeError("The bounded guest window ended")
        if not {"installed_firmware","operator","restarted","browser_observation","desktop-inputs.json","direct-payload.json","chocolatey-payload.json",
                "computer_provider","computer_provider_tests","direct_program_files","direct_onboarding","direct_preapproval","direct_restarted"}<=done:
            raise RuntimeError("One or more mandatory client observations are absent")


if __name__=="__main__":
    code=0
    try:
        controller()
    except Exception as error:
        # Subprocess output and credentials must never enter Actions logs.
        print("Private guest stopped:",type(error).__name__,flush=True)
        if isinstance(error,RuntimeError): print(str(error),flush=True)
        code=1
    finally:
        if WORK.exists():
            result=WORK/"controller-complete.json"
            draft=WORK/"controller-complete.new"
            with draft.open("x") as out:json.dump({"exit":code},out)
            os.replace(draft,result)
    raise SystemExit(code)
