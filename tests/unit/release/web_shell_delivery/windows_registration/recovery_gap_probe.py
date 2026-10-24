"""Ordinary-user native pending-record reads during a real NTFS publication gap.

The administrator fixture moves inert application bytes. No service, instance,
database, signing identity or product startup is created by this reader.
"""

import sys
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.application import (
    ApplicationCustodyError,
    require_windows_recovery_application,
    windows_update_completion,
    windows_update_prepublication,
    windows_update_recovery_reservation,
    windows_update_reservation,
)
from branespace.app.runtime.desktop import windows


def main():
    windows.user_sid()  # Requires the ordinary, unelevated token.
    app = Path(sys.argv[2]) / "recovery-7-1-10"
    identity = "b9e6149a-8324-4fab-aa59-037e3fe1a955"
    digest = "0123456789abcdef" * 4
    checkpoint = app.parent / "checkpoint-7"
    with windows_update_prepublication(checkpoint, identity, digest) as require:
        require()
        assert (checkpoint / "body.txt").read_bytes() == b"old"
    for fault in (1, 2, 3, 4):
        refused = app.parent / f"checkpoint-{fault}"
        try:
            with windows_update_prepublication(refused, identity, digest):
                raise AssertionError("Changed native checkpoint admitted backup recovery")
        except ApplicationCustodyError, OSError:
            pass
    print("ordinary-unmoved-checkpoint-and-changed-object-refusals-verified", flush=True)
    assert not app.exists()
    marker = app.parent / ("." + app.name + ".branespace-update-pending")
    before = marker.read_bytes()
    for reader, update_id, selected in (
        (windows_update_reservation, identity, digest),
        (windows_update_completion, identity, digest),
        (windows_update_recovery_reservation, str(uuid4()), digest),
        (windows_update_recovery_reservation, identity, "0" * 64),
    ):
        try:
            with reader(app, update_id, selected):
                raise AssertionError("Unbound or ordinary recovery read was admitted")
        except ApplicationCustodyError:
            pass
    require_windows_recovery_application(app, (identity, digest))
    with windows_update_recovery_reservation(app, identity, digest) as require:
        require()
        print("ordinary-recovery-gap-record-held", flush=True)
        assert sys.stdin.readline().strip() == "placed"
        require()
        assert app.is_dir() and marker.read_bytes() == before
        require_windows_recovery_application(app, (identity, digest))
        with windows_update_reservation(app, identity, digest):
            pass
    assert (app / "body.txt").read_bytes() == b"new"
    print("ordinary-recovery-gap-record-survived-native-moves", flush=True)


if __name__ == "__main__":
    main()
