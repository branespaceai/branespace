"""Rebuild native-wheel integrity records without attributing derived bytes upstream."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import stat
import zipfile
from dataclasses import replace

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def derive_wheel(wheel: LockedWheel, changes: dict[str, bytes]) -> LockedWheel:
    locked_wheel_scripts(wheel)
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as source:
        record = next(name for name in source.namelist() if name.endswith(".dist-info/RECORD"))
        if record in changes:
            raise ReleaseValidationError("derived RECORD must be constructed from final payloads")
        if any(name in source.namelist() for name in (record + ".jws", record + ".p7s")):
            raise ReleaseValidationError("cannot retain a signature over modified wheel bytes")
        rows = list(csv.reader(io.StringIO(source.read(record).decode())))
        for row in rows:
            contents = changes.get(row[0])
            if contents is not None:
                digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
                row[1:] = ["sha256=" + digest.decode(), str(len(contents))]
        additions = sorted(set(changes) - set(source.namelist()))
        for name in additions:
            contents = changes[name]
            digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
            rows.append([name, "sha256=" + digest.decode(), str(len(contents))])
        text = io.StringIO(newline="")
        csv.writer(text, lineterminator="\n").writerows(rows)
        replacements = {**changes, record: text.getvalue().encode()}
        with zipfile.ZipFile(output, "w") as destination:
            for member in source.infolist():
                destination.writestr(member, replacements.get(member.filename, source.read(member)))
            for name in additions:
                member = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                member.create_system = 3
                member.external_attr = (stat.S_IFREG | 0o644) << 16
                member.compress_type = zipfile.ZIP_DEFLATED
                destination.writestr(member, replacements[name])
    contents = output.getvalue()
    # Do not attribute derived bytes to an upstream download URL.
    derived = replace(wheel, contents=contents, sha256=_digest(contents), source_url=None)
    locked_wheel_scripts(derived)  # Validate the complete new RECORD, not just changed files.
    return derived
