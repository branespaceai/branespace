"""Dedicated framed peer of the verified native installation owner, never a CLI API."""

import os
import sys
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.custody.direct_update import (
    _owner_frame,
    _owner_reply,
    _package_owner_stream,
)
from branespace.app.runtime.custody.personal_backup import backup_liveness
from branespace.app.runtime.custody.registrations import (
    _package_owner_records,
    registered_package_consumers,
)
from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import DesktopServiceError

from .attach import Attach
from .checkpoint import digest
from .detach import Detach
from .discard import Discard, VerifyDetached
from .request import Request
from .restore import RestoreOld


def session(stream, worker):
    binding = b"0" * 64
    try:
        raw = _owner_frame(stream, 64 * 512 + 8192)
        binding = digest(raw).encode("ascii")
        request = Request.parse(raw)
        if bundles.shared_fingerprint(worker) != request.candidate:
            raise DesktopServiceError("replacement_changed")
        if request.mode == "detach":
            if worker != request.target or request.previous != request.candidate:
                raise DesktopServiceError("replacement_changed")
            anchor, records = _package_owner_records(b"".join(request.records))
            with registered_package_consumers(anchor, request.target, records) as snapshot:
                participant = Detach(anchor, snapshot, request.operation, binding.decode("ascii"))
                try:
                    _owner_reply(stream, "inspected", binding)
                    require_command(stream, "prepare", binding)
                    _owner_reply(stream, participant.prepare(), binding)
                    require_command(stream, "retire", binding)
                    participant.retire()
                finally:
                    participant.close()
        elif request.mode in {"discard", "verify-detached"}:
            participant = Discard(request) if request.mode == "discard" else VerifyDetached(request)
            try:
                _owner_reply(stream, "inspected", binding)
                require_command(stream, "prepare", binding)
                _owner_reply(stream, participant.prepare(), binding)
                require_command(stream, "retire", binding)
                participant.retire()
            finally:
                participant.close()
        elif request.mode in {"attach", "repair", "restore-old"}:
            participant = (
                RestoreOld(request, worker)
                if request.mode == "restore-old"
                else Attach(request, worker)
            )
            try:
                _owner_reply(stream, "inspected", binding)
                for command, operation in (
                    ("prepare", participant.prepare),
                    ("stop", participant.stopped),
                    ("backup", participant.backup),
                    ("publish", participant.publish),
                ):
                    require_command(stream, command, binding)
                    if command == "backup":
                        with backup_liveness(lambda: _owner_reply(stream, "backing_up", binding)):
                            state = operation()
                    else:
                        state = operation()
                    _owner_reply(stream, state, binding)
                require_command(stream, "finish", binding)
                participant.finish()
            finally:
                participant.close()
        else:
            raise DesktopServiceError("homebrew_repair_required")
        _owner_reply(stream, "completed", binding)
        return 0
    except Exception:
        with suppress(OSError):
            _owner_reply(stream, "unavailable", binding)
        return 1


def require_command(stream, expected, binding):
    if _owner_frame(stream, 96) != expected.encode("ascii") + b"\n" + binding + b"\n":
        raise DesktopServiceError("invalid_homebrew_handoff")


def main():
    if sys.platform != "darwin" or os.getuid() == 0 or len(sys.argv) != 2:
        return 1
    try:
        with _package_owner_stream() as stream:
            return session(stream, Path(sys.argv[1]))
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
