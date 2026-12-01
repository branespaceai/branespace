"""Obtain only Microsoft's matched public x64 WebDriver; exercise it in a new local profile."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import zipfile


def collect(kit, browser, version):
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,6}){3}", version):
        raise ValueError("Unexpected Edge product version")
    host = "msedgedriver.microsoft.com"
    source = f"https://{host}/{version}/edgedriver_win64.zip"
    with tempfile.TemporaryDirectory(prefix="branespace-edge-driver-") as drive:
        work = Path(drive)
        coordinate = kit / "inbox-edge-driver.json"
        record = coordinate.read_bytes()
        expected_files=json.loads((kit/"inputs.json").read_bytes())["kit_files"]
        if hashlib.sha256(record).hexdigest()!=expected_files[coordinate.name]:
            raise ValueError("The original Microsoft browser driver coordinate changed")
        initial=json.loads(record)
        inbox = initial["version"].split(".")[:3]==version.split(".")[:3]
        if inbox:
            archive=kit/"inbox-edge-driver.zip"
            if archive.is_symlink() or archive.stat().st_size!=initial["archive_bytes"]:
                raise ValueError("The selected original Microsoft EdgeDriver ZIP is unavailable")
            source=initial["source"]
            size=archive.stat().st_size
            with archive.open("rb") as stream:digest=hashlib.file_digest(stream,"sha256")
            if digest.hexdigest()!=initial["archive_sha256"]:
                raise ValueError("The selected original Microsoft EdgeDriver ZIP changed")
        else:
            archive = work / "driver.zip"
            digest = hashlib.sha256()
            with urlopen(Request(source), timeout=35) as upstream, archive.open("xb") as out:
                target = urlsplit(upstream.geturl())
                if (target.scheme, target.hostname, target.path) != ("https", host, f"/{version}/edgedriver_win64.zip") or target.query:
                    raise ValueError("Unexpected Microsoft driver delivery route")
                size = 0
                while chunk := upstream.read(1024 * 1024):
                    size += len(chunk)
                    if size > 64 * 1024**2:
                        raise ValueError("Unexpected driver archive size")
                    out.write(chunk)
                    digest.update(chunk)
        driver = work / "msedgedriver.exe"
        with zipfile.ZipFile(archive) as bundle:
            selected = [item for item in bundle.infolist() if item.filename=="msedgedriver.exe"]
            if len(selected)!=1 or not 1024*1024 < selected[0].file_size <= 128*1024**2:
                raise ValueError("Unexpected Microsoft driver archive layout")
            with bundle.open(selected[0]) as src, driver.open("xb") as dst:
                shutil.copyfileobj(src,dst)
        if inbox:
            with driver.open("rb") as original:binary=hashlib.file_digest(original,"sha256").hexdigest()
            if driver.stat().st_size!=initial["driver_bytes"] or binary!=initial["driver_sha256"]:
                raise ValueError("The selected original Microsoft EdgeDriver image changed")
        observer=kit / "edge_observation.py"
        expected=expected_files["edge_observation.py"]
        if hashlib.sha256(observer.read_bytes()).hexdigest()!=expected:
            raise ValueError("Reviewed browser check differs")
        receipt = work / "observation.json"
        # The collector verifies both native PE headers and Microsoft's signature
        # before it runs the downloaded file, and matches the installed browser.
        subprocess.run([sys.executable,"-I","-B",str(observer),"--edge",str(browser),
                        "--driver",str(driver),"--output",str(receipt)], check=True,
                       capture_output=True, timeout=160)
        row=json.loads(receipt.read_bytes())
        return {"phase":"driver_source","source":source,"zip_sha256":digest.hexdigest(),"bytes":size}, {"phase":"browser_observation", **row}
