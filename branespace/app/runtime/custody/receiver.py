"""One-attempt receipt of a stopped native updater's existing OS handles.

This private macOS transport grants no candidate trust, file replacement, storage
admission or restart by itself. The owning updater authenticates the candidate
and binds its plan before preparing the exact instance update. The native holder
keeps its originals on receipt, failure and controller loss. A lost transfer is
inspectable but never repeated; inspection cannot recover missing handles.
"""

import array
import os
import socket
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    _connect_control,
    _parse_object,
    send_control_payload,
)

from .updates import InstanceUpdateObservation


class NativeUpdateCustody:
    """Owned duplicates; consumers borrow or duplicate them, never unlock them."""

    def __init__(self, descriptors):
        self._descriptors = tuple(descriptors)
        self._owner = (os.getpid(), threading.get_ident())

    @property
    def descriptors(self) -> tuple[int, ...]:
        """Roles: config directory, installed lock, storage lock, control, Core, Shell."""
        if not self._descriptors or self._owner != (os.getpid(), threading.get_ident()):
            raise WebShellControlError("Native update custody is unavailable.")
        return self._descriptors

    def close(self):
        descriptors, self._descriptors = self._descriptors, ()
        for descriptor in descriptors:
            with suppress(OSError):
                os.close(descriptor)

    def __enter__(self):
        _ = self.descriptors
        return self

    def __exit__(self, *_):
        self.close()


def _request(observation, operation):
    if (
        sys.platform != "darwin"
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
        or type(observation) is not InstanceUpdateObservation
        or observation.state != "stopped"
        or not isinstance(observation.home, Path)
        or not observation.home.is_absolute()
        or observation.home.resolve(strict=True) != observation.home
    ):
        raise WebShellControlError("Native custody requires the exact stopped OS-user update.")
    identity = WebShellUpdateRequest(
        str(uuid4()),
        "prepare_update",
        observation.generation_id,
        observation.update_id,
        observation.selection_digest,
    )
    return identity.to_payload() | {
        "schema": "branespace.native_custody_request.v1",
        "operation": operation,
    }


def _receive(channel, request, *, transfer):
    descriptors = []
    retained = False
    deadline = time.monotonic() + 2.0

    def remaining():
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise WebShellControlError("Native custody response timed out.")
        channel.settimeout(timeout)

    try:
        # Rights accompany the first stream byte. Keep this first read bounded
        # to the header; subsequent plain reads cannot consume another frame.
        width = array.array("i").itemsize
        remaining()
        chunk, ancillary, flags, _ = channel.recvmsg(4, socket.CMSG_SPACE(16 * width))
        invalid = bool(flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC))
        for level, kind, raw in ancillary:
            if (level, kind) != (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                invalid = True
                continue
            values = array.array("i")
            values.frombytes(raw[: len(raw) - len(raw) % width])
            descriptors.extend(values)
            invalid |= len(raw) % width != 0
        if invalid or any(value < 3 for value in descriptors):
            raise WebShellControlError("Native custody descriptors are invalid.")
        for descriptor in descriptors:
            os.set_inheritable(descriptor, False)
        while len(chunk) < 4:
            remaining()
            part = channel.recv(4 - len(chunk))
            if not part:
                raise WebShellControlError("Native custody response ended early.")
            chunk += part
        count = int.from_bytes(chunk, "big")
        if not 0 < count <= 4092:
            raise WebShellControlError("Native custody response size is invalid.")
        body = bytearray()
        while len(body) < count:
            remaining()
            part = channel.recv(count - len(body))
            if not part:
                raise WebShellControlError("Native custody response ended early.")
            body.extend(part)
        value = _parse_object(bytes(body))
        expected = request | {"schema": "branespace.native_custody_result.v1"}
        if (
            set(value) != set(expected) | {"state", "descriptor_count"}
            or any(value[key] != item for key, item in expected.items())
            or type(value["version"]) is not int
            or type(value["state"]) is not str
            or value["state"] not in {"retained", "dispatched", "unavailable"}
            or type(value["descriptor_count"]) is not int
            or value["descriptor_count"] != len(descriptors)
            or (transfer and (value["state"] != "dispatched" or len(descriptors) != 6))
            or (not transfer and descriptors)
        ):
            raise WebShellControlError("Native custody response differs from this exact request.")
        if transfer:
            result = NativeUpdateCustody(descriptors)
            retained = True
            return result
        return value["state"]
    finally:
        if not retained:
            for descriptor in descriptors:
                with suppress(OSError):
                    os.close(descriptor)


def receive_native_update_custody(observation: InstanceUpdateObservation) -> NativeUpdateCustody:
    """Dispatch once. On any uncertainty, inspect; do not repeat this operation."""
    return _exchange(observation, "receive_custody", transfer=True)


def inspect_native_update_custody(observation: InstanceUpdateObservation) -> str:
    """Observe retained/dispatched/unavailable without transferring or replaying."""
    return _exchange(observation, "inspect_custody", transfer=False)


def _exchange(observation, operation, *, transfer):
    result = None
    try:
        request = _request(observation, operation)
        with _connect_control(observation.home, 2.0) as channel:
            send_control_payload(channel, request)
            result = _receive(channel, request, transfer=transfer)
    except BaseException as error:
        if type(result) is NativeUpdateCustody:
            result.close()
        if isinstance(error, (OSError, ValueError, WebShellControlError)):
            raise WebShellControlError(
                "Native update custody is unconfirmed; inspect without repeating transfer."
            ) from error
        raise
    return result
