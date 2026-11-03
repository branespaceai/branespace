"""Closed public coordinates from the verified native Homebrew parent."""

import os
import pwd
import re
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.custody.registrations import _registration_facts
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import ServicePaths, absolute

from .checkpoint import Checkpoint, identifier, sha256


@dataclass(frozen=True)
class Request:
    mode: str
    operation: str
    target: Path
    previous: str
    candidate: str
    records: tuple[bytes, ...]

    @classmethod
    def parse(cls, raw):
        header, mode, operation, target, previous, candidate, body = raw.split(b"\n", 6)
        mode = mode.decode("ascii")
        if header != b"branespace.homebrew_owner.v1" or mode not in {
            "detach",
            "attach",
            "repair",
            "discard",
            "verify-detached",
            "restore-old",
        }:
            raise DesktopServiceError("invalid_homebrew_handoff")
        lines = body.split(b"\n")
        if lines[-1] or (len(lines) - 1) % 7 or not 1 <= (len(lines) - 1) // 7 <= 64:
            raise DesktopServiceError("invalid_homebrew_handoff")
        records = tuple(b"\n".join(lines[i : i + 7]) + b"\n" for i in range(0, len(lines) - 1, 7))
        labels = set()
        for record in records:
            fields = record.splitlines()
            if (
                len(record) >= 512
                or fields[0] != b"branespace.package_consumer.v1"
                or fields[1] != str(os.getuid()).encode("ascii")
                or fields[-1] != b"active"
                or fields[2] in labels
                or re.fullmatch(rb"ai\.branespace\.desktop\.[0-9a-f]{24}", fields[2]) is None
            ):
                raise DesktopServiceError("invalid_homebrew_handoff")
            labels.add(fields[2])
        return cls(
            mode,
            identifier(operation.decode("ascii")),
            absolute(target.decode("utf-8")),
            sha256(previous.decode("ascii")),
            sha256(candidate.decode("ascii")),
            records,
        )

    def checkpoint(self):
        # The root parent never supplies a private home. The label locates only
        # this account's already-saved operational record; no source is executed.
        user = Path(pwd.getpwuid(os.getuid()).pw_dir)
        anchor = ServicePaths(user, user, "darwin")
        checkpoint = Checkpoint(anchor, self.operation)
        consumers = checkpoint.consumers()
        observed = tuple(
            (
                "\n".join(
                    (*_registration_facts(saved.paths, saved.selection, str(os.getuid())), "active")
                )
                + "\n"
            ).encode("ascii")
            for saved in consumers
        )
        if sorted(observed) != sorted(self.records):
            raise DesktopServiceError("invalid_homebrew_handoff")
        for saved in consumers:
            if (
                saved.selection.interpreter
                != self.target / "Contents/Resources/runtime/bin/python3.14"
            ):
                raise DesktopServiceError("registration_changed")
        checkpoint.anchor = consumers[0].paths
        return checkpoint
