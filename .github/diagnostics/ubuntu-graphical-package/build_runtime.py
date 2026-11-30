"""Assemble the Linux x86-64 runtime using the normal R&D preparers and selected Git roots."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

os.umask(0o077)
stage=Path("/work")
inputs=Path("/in")
wheels=stage/"public/wheels"
core=stage/"core"
plugins=stage/"plugins"
sys.path.insert(0,str(core))
from tools.release_foundation.python_wheel import LockedWheel, inspect_locked_wheelhouse
from tools.web_shell.distribution.starter_plugins import PluginSource
from tools.web_shell.linux import application_runtime, odbc_wheel, python_runtime
from tools.web_shell.linux.python_notices import NoticeInputs

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def main():
    public=stage/"public"
    result=stage/"result"
    result.mkdir(mode=0o700)
    print("BEGIN_PINNED_PYTHON",flush=True)
    base=stage/"prepared-python"
    py=python_runtime.prepare_python(public/"python-full.tar.zst",architecture="x86_64",
        notices=NoticeInputs(public/"standalone-downloads.json",public/"zstd.tar.gz",public/"zlib-ng.tar.gz"),
        workspace=stage/"work-python",output=base)
    print("PINNED_PYTHON_PREPARED",py["architecture"],py["source"]["sha256"],flush=True)
    preliminary=stage/"work-odbc"
    preliminary.mkdir(mode=0o700)
    original=wheels/odbc_wheel.X86_64_WHEEL_FILENAME
    raw=original.read_bytes()
    native,recipe=odbc_wheel.prepare_pyodbc(LockedWheel(original.name,"5.3.0",hashlib.sha256(raw).hexdigest(),raw),
        architecture="x86_64",unixodbc_source=public/"unixODBC.tar.gz",workspace=preliminary)
    print("PRIVATE_ODBC_MEASURED",native.sha256,flush=True)
    records=json.loads((inputs/"desktop-wheel-inputs.json").read_bytes())
    destination=stage/"locked-wheels";destination.mkdir(mode=0o700)
    lock='lock-version = "1.0"\n'
    for row in records:
        name=row["name"];filename=row["filename"]
        source=wheels/filename
        if digest(source)!=row["sha256"]: raise ValueError("Input wheel differs: "+name)
        packaged=destination/filename
        if name=="pyodbc":
            packaged.write_bytes(native.contents)
            source_url="urn:branespace:rnd:derived-wheel:sha256:"+native.sha256
        else:
            shutil.copyfile(source,packaged)
            source_url=row.get("url","urn:branespace:rnd:core-fee92b7a:sha256:"+row["sha256"])
        packaged.chmod(0o600)
        if name=="pip": continue
        lock+="\n[[packages]]\nname = "+json.dumps(name)+"\nversion = "+json.dumps(row["version"])+"\n[[packages.wheels]]\nname = "+json.dumps(filename)+"\nurl = "+json.dumps(source_url)+"\n[packages.wheels.hashes]\nsha256 = "+json.dumps(digest(packaged))+"\n"
    lockfile=result/"pylock.linux-x86_64.toml";lockfile.write_text(lock)
    inventory=inspect_locked_wheelhouse(destination,lockfile.read_bytes())
    if len(inventory)!=38: raise ValueError("Incomplete Linux desktop closure")
    print("DESKTOP_WHEELS_AUTHENTICATED",len(inventory),flush=True)
    providers="c73677b736b98bcb35c188d082a51eeaca6b25bc"
    sources=(
        PluginSource(core,"fee92b7a870c68870858ac190409b8cf9936a2e7","plugins"),
        PluginSource(plugins,providers,"."),
        PluginSource(plugins,providers,"agentic_computer_resource_local/plugins"),
    )
    prepared=result/"prepared"
    facts=application_runtime.prepare_runtime(python_base=base,
        expected_python_preparation_sha256=digest(base/"preparation.json"),
        wheelhouse=destination,dependency_lock=lockfile,plugin_sources=sources,
        tcl_source=public/"tcl.tar.gz",tk_source=public/"tk.tar.gz",
        workspace=stage/"work-desktop",output=prepared,architecture="x86_64")
    starter=json.loads((prepared/"starter/starter-plugins.json").read_bytes())
    result_info={"qualified":False,"source_core":sources[0].commit,"source_plugins":providers,
        "packages":len(facts["packages"]),"starter_plugins":len(starter["plugins"]),
        "runtime_preparation_sha256":digest(prepared/"runtime/desktop-runtime.json"),
        "python_source_sha256":py["source"]["sha256"],
        "odbc_sha256":native.sha256,"dependency_lock_sha256":digest(lockfile),
        "starter_sha256":digest(prepared/"starter/starter-plugins.json")}
    (result/"native-result.json").write_text(json.dumps(result_info,indent=2)+"\n")
    (result/"odbc-recipe.json").write_text(json.dumps(recipe,indent=2)+"\n")
    print("REAL_GRAPHICAL_RUNTIME_PREPARED",json.dumps(result_info),flush=True)
if __name__=="__main__":main()
