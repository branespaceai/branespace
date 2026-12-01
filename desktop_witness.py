"""Validate the two exact public product records before returning their original bytes."""
import base64
import hashlib
import json
import re


def require(value):
    if not value:
        raise ValueError("Desktop evidence differs from its bounded schema")


def capture(message, area):
    require(type(message) is dict and set(message)=={"name","sha256","contents"})
    name=message["name"]
    require(name in {"desktop-inputs.json","direct-payload.json","chocolatey-payload.json"})
    require(type(message["contents"]) is str and 0<len(message["contents"])<=5500)
    raw=base64.b64decode(message["contents"],validate=True)
    require(0<len(raw)<=4096 and hashlib.sha256(raw).hexdigest()==message["sha256"])
    def unique(pairs):
        require(len(pairs)==len(dict(pairs)))
        return dict(pairs)
    record=json.loads(raw,object_pairs_hook=unique)
    full=r"[a-f0-9]{64}"
    if name=="desktop-inputs.json":
        require(set(record)=={"schema_id","schema_version","release","source_pins","observed_host","artifacts"})
        require(record["schema_id"]=="branespace.desktop_release_inputs.v1" and type(record["schema_version"]) is int and record["schema_version"]==1)
        require(record["release"]=={"product":"branespace","version":"0.1.0"})
        pins=record["source_pins"]; require(set(pins)=={"core"} and set(pins["core"])=={"repository_id","commit"})
        require(pins["core"]["repository_id"]=="branespace" and re.fullmatch(r"[a-f0-9]{40}",pins["core"]["commit"]))
        host=record["observed_host"]
        require(host=={"operating_system":"windows","operating_system_version":"10.0.26300","architecture":"x86_64",
                      "python_implementation":"CPython","python_version":"3.14.8","libc_family":"","libc_version":"",
                      "windows_kind":"client","systemd_version":0})
        hashes=record["artifacts"]
        require(set(hashes)=={"core_wheel","runtime_preparation","dependency_lock","starter_inventory"})
        for value in hashes.values():
            require(set(value)=={"sha256"} and re.fullmatch("(?:sha256:)?"+full,value["sha256"]))
    else:
        require(set(record)=={"schema","version","architecture","compatibility_sha256","archive_sha256","archive_bytes","installer_sha256","installer_bytes"})
        require(record["schema"]=="branespace.windows_download.v1" and record["version"]=="0.1.0" and record["architecture"]=="x86_64")
        for field in ("compatibility_sha256","archive_sha256","installer_sha256"):
            require(re.fullmatch(full,record[field]))
        require(type(record["archive_bytes"]) is int and 1<=record["archive_bytes"]<=512*1024**2)
        require(type(record["installer_bytes"]) is int and 256<=record["installer_bytes"]<=4*1024**2)
    target=area/name
    if target.exists():
        require(target.read_bytes()==raw)
    else:
        with target.open("xb") as output:
            output.write(raw)
    return {"role":name,"bytes":len(raw),"sha256":message["sha256"]}
