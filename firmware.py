"""Boot only stock Microsoft-keyed firmware and an empty disk. Inspect the actual guest devices."""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time


def wait_socket(path, process):
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError(f"{path.name} process returned {process.returncode}")
        if path.is_socket():
            return
        time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for {path.name}")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(4)


fw = Path("/usr/share/OVMF")
code = fw / "OVMF_CODE_4M.ms.fd"
enrolled = fw / "OVMF_VARS_4M.ms.fd"
profiles = []
for item in Path("/usr/share/qemu/firmware").glob("*.json"):
    doc = json.loads(item.read_bytes())
    features = doc.get("features", [])
    mapping = doc.get("mapping", {})
    executable = mapping.get("executable", {}).get("filename", "")
    variable = mapping.get("nvram-template", {}).get("filename", "")
    if executable and variable and Path(executable).resolve() == code.resolve() and Path(variable).resolve() == enrolled.resolve():
        profiles.append((item.name, features))
vars_raw = enrolled.read_bytes()
certs = [item for item in ("Microsoft Windows Production PCA 2011", "Microsoft Corporation UEFI CA 2011",
                           "Microsoft Windows UEFI CA 2023", "Windows UEFI CA 2023", "Microsoft UEFI CA 2023")
         if item.encode() in vars_raw]
profile_verified = any("secure-boot" in f and "enrolled-keys" in f for _, f in profiles) and bool(certs)
with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory, ExitStack() as cleanup:
    base = Path(directory)
    storage = base / "state"
    storage.mkdir(mode=0o700)
    tpm_socket = base / "tpm.sock"
    qmp = base / "qmp.sock"
    nvram = base / "nvram.fd"
    shutil.copyfile(enrolled, nvram)
    disk = base / "unused.qcow2"
    subprocess.run(["/usr/bin/qemu-img", "create", "-q", "-f", "qcow2", str(disk), "80G"], check=True)
    tpm = subprocess.Popen(["/usr/bin/swtpm", "socket", "--tpm2", "--tpmstate", f"dir={storage}",
                            "--ctrl", f"type=unixio,path={tpm_socket}", "--flags", "not-need-init"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    cleanup.callback(stop, tpm)
    wait_socket(tpm_socket, tpm)
    args = ["/usr/bin/qemu-system-x86_64", "-machine", "q35,smm=on", "-accel", "kvm", "-cpu", "host",
            "-smp", "2", "-m", "4096", "-display", "none", "-serial", "none", "-monitor", "none",
            "-nic", "none", "-no-reboot", "-global", "driver=cfi.pflash01,property=secure,value=on",
            "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
            "-drive", f"if=pflash,unit=1,format=raw,file={nvram}", "-drive", f"if=ide,format=qcow2,file={disk}",
            "-chardev", f"socket,id=chrtpm,path={tpm_socket}", "-tpmdev", "emulator,id=tpm0,chardev=chrtpm",
            "-device", "tpm-crb,tpmdev=tpm0", "-qmp", f"unix:{qmp},server=on,wait=off"]
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    cleanup.callback(stop, process)
    wait_socket(qmp, process)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(12)
        conn.connect(str(qmp))
        stream = conn.makefile("rwb", buffering=0)
        if "QMP" not in json.loads(stream.readline()):
            raise ValueError("QMP greeting missing.")

        def query(command):
            stream.write(json.dumps({"execute": command, "id": command}).encode() + b"\n")
            while data := stream.readline():
                row = json.loads(data)
                if row.get("id") == command:
                    return row["return"]
            raise ValueError("QMP connection closed.")

        query("qmp_capabilities")
        time.sleep(5)
        observed = {
            "status": query("query-status"), "kvm": query("query-kvm"), "tpm": query("query-tpm"),
            "vcpus": len(query("query-cpus-fast")), "memory": query("query-memory-size-summary")["base-memory"],
            "firmwareProfiles": profiles, "enrolledMicrosoftSubjects": certs, "microsoftFirmwareVerified": profile_verified,
            "firmwareSha256": hashlib.sha256(code.read_bytes()).hexdigest(),
            "enrolledVarsSha256": hashlib.sha256(vars_raw).hexdigest(), "virtualDiskGiB": 80,
            "passedTPM2LaunchFlag": True, "windowsMediaMounted": False, "guestNetworkConfigured": False,
            "spaceAfterTools": shutil.disk_usage(directory).free,
        }
        if not (observed["status"]["running"] and observed["kvm"]["enabled"] and observed["tpm"][0]["model"] == "tpm-crb"
                and observed["tpm"][0]["options"]["type"] == "emulator" and observed["vcpus"] == 2
                and observed["memory"] == 4 * 2**30 and tpm.poll() is None):
            raise ValueError("Concurrent hardware inspection did not match.")
        print("FIRMWARE_KVM_TPM", json.dumps(observed, sort_keys=True), flush=True)
        query("quit")
    if process.wait(10) != 0:
        raise RuntimeError("The blank-firmware guest did not exit normally.")
