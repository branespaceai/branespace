"""Admit a native recipe only after independent pins match every original source file."""
import base64
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import tempfile
import zipfile

spec=importlib.util.spec_from_file_location("fixed_chocolatey_bridge",Path(__file__).with_name("pack_bridge.py"))
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
NAME=bridge.NAME
MAX_SOURCE=132*1024
CHUNK=6000
HASH=re.compile(r"[a-f0-9]{64}")

def check(ok):
    if not ok:raise ValueError("Unexpected frozen Chocolatey handoff")

def pins(raw,manifest,core):
    obj=bridge.decode(raw)
    check(set(obj)=={"core","manifest_sha256","source_files","scope"} and obj["core"]==core and obj["scope"]=="real-owner")
    check(obj["manifest_sha256"]==hashlib.sha256(manifest.read_bytes()).hexdigest() and set(obj["source_files"])==bridge.SOURCES)
    for record in obj["source_files"].values():
        check(set(record)=={"bytes","sha256"} and type(record["bytes"]) is int and 0<record["bytes"]<96*1024 and HASH.fullmatch(record["sha256"]))
    check(obj["source_files"]["tools/payload.json"]==bridge.facts(manifest.read_bytes()))
    return obj

def accept_chunk(msg,area):
    check(set(msg)=={"sha256","offset","length","data"} and HASH.fullmatch(msg["sha256"]))
    end=msg["length"];offset=msg["offset"]
    check(type(end) is int and type(offset) is int and 512<=end<=MAX_SOURCE and 0<=offset<end)
    check(type(msg["data"]) is str and 1<=len(msg["data"])<=CHUNK*4//3+4)
    block=base64.b64decode(msg["data"],validate=True)
    check(len(block)==min(CHUNK,end-offset) and offset%CHUNK==0)
    staged=area/"recipe-candidate.partial"
    dest=area/"recipe-candidate.zip"
    check(not dest.exists())
    if offset==0:
        with staged.open("xb") as out:out.write(block)
    else:
        check(staged.is_file() and staged.stat().st_size==offset)
        with staged.open("ab") as out:out.write(block)
    if staged.stat().st_size<end:return None
    check(hashlib.sha256(staged.read_bytes()).hexdigest()==msg["sha256"])
    staged.rename(dest)
    return {"sha256":msg["sha256"],"bytes":end}

def approved(area,core):
    expected=pins((area/"recipe-selection.json").read_bytes(),area/"chocolatey-payload.json",core)
    observed,files=bridge.read_selection(area/"recipe-candidate.zip")
    check(observed==expected and files["tools/payload.json"]==(area/"chocolatey-payload.json").read_bytes())
    # Transport the exact five admitted member bodies; no opaque ZIP data or
    # variable creation metadata from the interactive guest leaves this host.
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w") as z:
        for name,body in sorted({**files,"source.json":bridge.encoded(expected)}.items()):
            entry=zipfile.ZipInfo(name,(1980,1,1,0,0,0))
            entry.external_attr=0o100600<<16
            z.writestr(entry,body)
    return out.getvalue(),observed,files

def admit_return(area,raw,core,out):
    _,observed,files=approved(area,core)
    entries=bridge.members(raw,17*1024**2)
    check(set(entries)=={NAME,"unsigned-recipe.json"} and len(entries["unsigned-recipe.json"])<=8192)
    receipt=bridge.package_receipt(entries[NAME],observed,files)
    check(bridge.encoded(receipt)==entries["unsigned-recipe.json"] and receipt["scope"]=="real-owner")
    check(not out.exists())
    with tempfile.TemporaryDirectory(dir=area.parent) as temp:
        d=Path(temp)/"unsigned-chocolatey";d.mkdir()
        for name,body in entries.items():(d/name).write_bytes(body)
        os.rename(d,out)
    return {"package_bytes":receipt["package_bytes"],"sha256":receipt["package_sha256"]}
