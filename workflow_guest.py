"""Wait inside one bounded Actions job while the publisher verifies a completed upload."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent

def check(test):
    if not test:raise RuntimeError("The private Windows workflow state could not be verified")

def checked_owner_pair(work):
    observed=work/"verified-owner-package-inventory.json"
    check(observed.is_file() and not observed.is_symlink() and 0<observed.stat().st_size<=4096)
    rows=json.loads(observed.read_bytes())
    base=work/"returned-packages"
    check(set(rows)=={"direct","chocolatey"}=={p.name for p in base.iterdir()} and not base.is_symlink())
    for owner,row in rows.items():
        path=base/owner
        check(path.is_dir() and not path.is_symlink() and
              set(row)=={"archive_sha256","archive_bytes","installer_sha256","manifest_sha256"} and
              {child.name for child in path.iterdir()}=={"application.zip","BranespaceInstaller.exe","payload.json"})
        for name,key in (("application.zip","archive_sha256"),("BranespaceInstaller.exe","installer_sha256"),
                         ("payload.json","manifest_sha256")):
            file=path/name
            check(file.is_file() and not file.is_symlink())
            if name=="application.zip":check(0<file.stat().st_size==row["archive_bytes"]<=512*1024**2)
            if name=="payload.json":
                check(0<file.stat().st_size<=4096 and file.read_bytes()==(work/"evidence"/(owner+"-payload.json")).read_bytes())
            with file.open("rb") as stream:check(hashlib.file_digest(stream,"sha256").hexdigest()==row[key])

def run(action):
    check(os.environ.get("GITHUB_RUN_ATTEMPT")=="1" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted")
    work=(Path(os.environ["RUNNER_TEMP"])/"branespace-windows11-ephemeral").resolve(strict=True)
    pid_file=work/"controller.json";status=work/"controller-complete.json"
    if action=="start":
        check(not pid_file.exists() and not status.exists())
        with (work/"controller-log.txt").open("xb") as log:
            child=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"run_guest.py")],cwd=HERE,
                stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        with pid_file.open("x") as f:json.dump({"pid":child.pid},f)
        print("Started the private native Windows controller.",flush=True)
        return 0
    pid=json.loads(pid_file.read_bytes())["pid"]
    check(type(pid) is int and pid>1)
    maximum=int((Path(os.environ["RUNNER_TEMP"])/"branespace-win11-job-start").read_text())+88*60
    progress=work/"native-client-receipt.jsonl";read_head=work/"last-public-byte.txt"
    offset=int(read_head.read_text()) if read_head.exists() else 0
    while time.time()<maximum:
        if progress.is_file():
            with progress.open("rb") as inp:
                inp.seek(offset)
                while True:
                    row=inp.readline(26000)
                    if not row or not row.endswith(b"\n"):break
                    # Only the native controller's typed public measurements reach logs.
                    obj=json.loads(row);print(json.dumps(obj,separators=(",",":")),flush=True)
                    offset=inp.tell()
            read_head.write_text(str(offset))
        if action=="recipe" and (work/"unsigned-chocolatey/unsigned-recipe.json").is_file():
            with open(os.environ["GITHUB_OUTPUT"],"a") as out:out.write("recipe=true\n")
            return 0
        if action=="owners" and (work/"verified-owner-package-inventory.json").is_file():
            checked_owner_pair(work)
            with open(os.environ["GITHUB_OUTPUT"],"a") as out:out.write("owners=true\n")
            return 0
        if status.is_file():
            finished=json.loads(status.read_bytes())
            check(set(finished)=={"exit"} and type(finished["exit"]) is int and finished["exit"] in (0,1))
            if action in ("recipe","owners"):
                with open(os.environ["GITHUB_OUTPUT"],"a") as out:out.write(action+"=false\n")
                return 0
            return finished["exit"]
        try:os.kill(pid,0)
        except ProcessLookupError:raise RuntimeError("The Windows controller exited before closing its attempt")
        time.sleep(2)
    raise RuntimeError("The single Windows job's observation window ended")

if __name__=="__main__":
    os.umask(0o077)
    p=argparse.ArgumentParser();p.add_argument("action",choices=("start","owners","recipe","finish"));args=p.parse_args()
    try:sys.exit(run(args.action))
    except (OSError,KeyError,ValueError,RuntimeError) as e:
        print("Private Windows supervisor stopped: "+type(e).__name__,flush=True);sys.exit(1)
