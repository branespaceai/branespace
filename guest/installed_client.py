"""Run the normal release-wheel and built Web Shell entry points in a disposable client home."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import queue
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import build_opener, ProxyHandler
import zipfile


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def emit(kind, **facts):
    # Output is limited to explicitly selected measurements. Subprocess streams,
    # account names, home paths and one-time launch URLs do not enter the receipt.
    sys.stdout.write(json.dumps({"phase": kind, **facts}, sort_keys=True) + "\n")
    sys.stdout.flush()


def read_json(path):
    return json.loads(path.read_bytes())


def runtime_binaries(kit, work, config, system_node):
    archive = kit / "built-shell.tar.gz"
    if digest(archive) != config["shell_sha256"]:
        raise ValueError("Built Shell digest differs.")
    dist = work / "dist"
    dist.mkdir()
    names = set()
    with tarfile.open(archive, "r:gz") as release:
        for entry in release:
            path = PurePosixPath(entry.name)
            if path.parts[:2] != ("branespace-web-shell", "dist"):
                continue
            selected = path.parts[2:]
            if not selected:
                continue
            if any(part in {"", ".", ".."} or ":" in part or "\\" in part for part in selected):
                raise ValueError("Invalid built Shell entry.")
            if path.as_posix() in names:
                raise ValueError("Repeated built Shell entry.")
            names.add(path.as_posix())
            output = dist.joinpath(*selected)
            if entry.isdir():
                output.mkdir(exist_ok=True, parents=True)
                continue
            if not entry.isfile() or entry.size > 32 * 1024**2:
                raise ValueError("Unexpected built Shell entry.")
            output.parent.mkdir(exist_ok=True, parents=True)
            with release.extractfile(entry) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target)
    if not (dist / "index.html").is_file():
        raise ValueError("Built Shell entry point is absent.")
    if system_node is not None:
        return system_node, dist
    zip_path = kit / "node-win-x64.zip"
    if digest(zip_path) != config["node_sha256"]:
        raise ValueError("Windows Node archive differs.")
    node = work / "node.exe"
    with zipfile.ZipFile(zip_path) as upstream, upstream.open("node-v24.16.0-win-x64/node.exe") as src, node.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    if digest(node) != config["node_exe_sha256"]:
        raise ValueError("Windows Node executable differs.")
    return node, dist


def free_ports():
    with socket.socket() as first, socket.socket() as second:
        for item in (first, second):
            item.bind(("127.0.0.1", 0))
        return first.getsockname()[1], second.getsockname()[1]


def fetch(origin, suffix, deadline):
    reader = build_opener(ProxyHandler({}))
    while time.monotonic() < deadline:
        try:
            with reader.open(origin + suffix, timeout=2) as response:
                if response.status==200:
                    return response.read(2 * 1024**2)
        except (OSError, URLError):
            time.sleep(.25)
    raise RuntimeError("Private service missed its readiness deadline.")


def stop(process):
    if process.poll() is None:
        if sys.platform=="win32":
            subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/taskkill.exe"),"/F","/T","/PID",str(process.pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
        else:
            process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=8)


def shell_check(kit, work, python, node, dist, roots, home, browser, headless, ports, profile):
    core_port,shell_port=ports
    origin=f"http://127.0.0.1:{shell_port}"
    core_origin=f"http://127.0.0.1:{core_port}"
    with ExitStack() as cleanup:
        core=subprocess.Popen([str(python),"-I","-B","-u","-m","branespace","serve","--home",str(home),"--plugin-source-root",str(roots),"--host","127.0.0.1","--port",str(core_port),"--shell-url",origin+"/"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        cleanup.callback(stop,core)
        handoffs=queue.Queue(maxsize=1)
        observations={"out_lines":0,"err_lines":0,"readiness_failure":False,"invalid_origin":False,"no_launch":False,"launcher_failed":False}
        def read_output(stream, channel):
            for row in iter(stream.readline,b""):
                observations[channel+"_lines"]+=1
                prefix=b"Trusted Web Shell launch URL: "
                if row.lstrip().startswith(prefix) and handoffs.empty():
                    handoffs.put(row.lstrip()[len(prefix):].strip().decode("ascii"))
                for name,fragment in (("readiness_failure",b"could not become ready"),("invalid_origin",b"readiness origin is invalid"),("no_launch",b"trusted launch was not issued"),("launcher_failed",b"launch stopped")):
                    if fragment in row: observations[name]=True
        for channel,stream in (("out",core.stdout),("err",core.stderr)):
            threading.Thread(target=read_output,args=(stream,channel),daemon=True).start()
        direct=json.loads(fetch(core_origin,"/api/v1/status",time.monotonic()+60))
        if direct.get("healthy") is not True:
            raise ValueError("Core reported unhealthy.")
        emit("core_http",status=200,healthy=True,checks=len(direct["checks"]))
        env={**os.environ,"BRANESPACE_SHELL_HOST":"127.0.0.1","BRANESPACE_SHELL_PORT":str(shell_port),"BRANESPACE_CORE_ORIGIN":core_origin,"BRANESPACE_SHELL_DIST":str(dist)}
        server=subprocess.Popen([str(node),str(kit/"serving/server.mjs")],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cleanup.callback(stop,server)
        page=fetch(origin,"/",time.monotonic()+20)
        if b"branespace.ai" not in page or b"/assets/" not in page:
            raise ValueError("Production Shell HTML differs.")
        proxied=json.loads(fetch(origin,"/api/v1/status",time.monotonic()+12))
        if proxied.get("healthy") is not True:
            raise RuntimeError("Real Shell proxy did not reach Core.")
        emit("shell_http",html=True,proxy_healthy=True)
        try:
            key=handoffs.get(timeout=45)
        except queue.Empty:
            emit("launcher_observation",**observations,exit_code=core.poll())
            raise RuntimeError("Supervisor launch handoff unavailable") from None
        if not key.startswith(origin+"/#"):
            raise ValueError("Active local launch handoff did not match the Shell.")
        result=subprocess.run([str(node),str(kit/"edge_shell.mjs")],input=json.dumps({"browser":str(browser),"directory":str(profile),"launch":key,"origin":origin,"headless":headless}).encode(),capture_output=True,timeout=125)
        del key
        if result.stdout:
            public=json.loads(result.stdout)
            keys={"mounted","controls","title","fragmentCleared","correctOrigin","paired","responses"}
            if set(public)!=keys or set(public["responses"])-{"/api/v1/shell/authority-handoff","/api/v1/shell/presenter-sessions"}:
                raise ValueError("Unexpected browser receipt.")
            emit("edge",**public)
        if result.returncode:
            stages=("startup","discovery","channel","navigate","observe")
            failed_stage=next((stage for stage in stages if b"Private browser stage "+stage.encode()+b" failed." in result.stderr),"unknown")
            emit("browser_failed",stage=failed_stage,exit_code=result.returncode)
            raise RuntimeError("Private browser pairing did not complete.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--kit",type=Path,required=True)
    parser.add_argument("--work",type=Path,help="A caller-owned fresh temporary work area for the installed operator.")
    parser.add_argument("--browser",type=Path,required=True)
    parser.add_argument("--python",type=Path,help="An already verified rehearsal-only virtual environment for the local harness check.")
    parser.add_argument("--system-node",type=Path,help="Local host-only harness rehearsal.")
    parser.add_argument("--headless",action="store_true")
    args=parser.parse_args()
    kit=args.kit.resolve(strict=True)
    config=read_json(kit/"inputs.json")
    if args.system_node is not None and sys.platform=="win32":
        raise ValueError("Windows uses its verified Node distribution.")
    for rel,expected in config["kit_files"].items():
        if digest(kit/rel)!=expected:
            raise ValueError("A reviewed guest input differs.")
    if args.work:
        work=args.work.resolve(strict=True)
        if work.parent!=Path(tempfile.gettempdir()).resolve() or not work.name.startswith("brn-win11-installed-") or any(work.iterdir()):
            raise ValueError("Existing Windows smoke directory is not a fresh isolated temporary root")
    else:
        work=Path(tempfile.mkdtemp(prefix="brn-win11-installed-")).resolve()
    emit("started",core_sha256=config["wheel_sha256"],shell_sha256=config["shell_sha256"])
    node,dist=runtime_binaries(kit,work,config,args.system_node)
    wheels=kit/"win_amd64"
    roots=kit/"core-plugins"
    hashes=read_json(kit/"wheel-files.json")
    if {x.name for x in wheels.glob("*.whl")}!=set(hashes) or any(digest(wheels/name)!=sha for name,sha in hashes.items()):
        raise ValueError("Selected wheel inventory differs.")
    expected=read_json(kit/"core-contract-files.json")
    if {p.relative_to(roots).as_posix():digest(p) for p in roots.rglob("*") if p.is_file()}!=expected:
        raise ValueError("Selected Core steward inputs differ.")
    if args.python:
        python=args.python.absolute()
        if not python.is_file():
            raise ValueError("The selected rehearsal-only interpreter is absent.")
    else:
        venv=work/"env"
        subprocess.run([sys.executable,"-I","-B","-m","venv",str(venv)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        python=venv/"Scripts/python.exe"
        subprocess.run([str(python),"-I","-B","-m","pip","--isolated","--disable-pip-version-check","--no-cache-dir","install","--no-index","--require-hashes","--find-links",str(wheels),"-r",str(kit/"windows-server-extra.txt")],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=180)
    cmd=[str(python),"-I","-B","-m","branespace"]
    home=work/"home"
    init=subprocess.run([*cmd,"init","--home",str(home)],capture_output=True,check=True,timeout=100)
    if b"Applied migrations:" not in init.stdout:
        raise RuntimeError("New private home was not observed.")
    doctor=subprocess.run([*cmd,"doctor","--home",str(home),"--plugin-source-root",str(roots)],capture_output=True,check=True,timeout=100)
    if b"Kernel status: healthy" not in doctor.stdout:
        raise RuntimeError("Doctor did not report healthy.")
    emit("installed_core",version="0.1.0",sqlite_initialized=True,doctor_healthy=True)
    host=subprocess.run([str(python),"-I","-B","-c","import dataclasses,json; from branespace.app.runtime.web_shell.runtime_support import current_host; print(json.dumps(dataclasses.asdict(current_host())))"],capture_output=True,check=True,timeout=20)
    native=json.loads(host.stdout)
    fields={"operating_system","os_version","architecture","python_implementation","python_version","libc_family","libc_version","windows_kind","systemd_version"}
    if set(native)!=fields:
        raise ValueError("Unexpected Core host observation shape.")
    emit("core_host",**native)
    ports=free_ports()
    profile=work/"edge-profile"
    profile.mkdir()
    for launch in (1,2):
        emit("launch",ordinal=launch)
        shell_check(kit,work,python,node,dist,roots,home,args.browser,args.headless,ports,profile)
    emit("restarted",same_home=True,same_origins=True,same_browser_profile=True,launches=2)
    emit("complete",ok=True)


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        emit("failed",category=type(error).__name__)
        sys.exit(1)
