"""One-attempt receipt of a stopped native updater's existing OS handles.

This private macOS/Linux transport grants no candidate trust, file replacement, storage
admission or restart by itself. The owning updater authenticates the candidate
and binds its plan before preparing the exact instance update. The native holder
keeps its originals on receipt, failure and controller loss. The exact receiver
may request takeover or same-PID service resume. Distinct private completion
bytes prove retired-holder custody or a ready resumed service; service readiness
never permits installer adoption. Lost mutations are inspectable but never
repeated. Explicit exact-intent repair can obtain a new grant only after the
holder proves that the old peer process and its completion reader have departed.
"""

import array
import hashlib
import json
import os
import select
import socket
import stat
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from uuid import UUID, uuid4

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    _connect_control,
    _parse_object,
    send_control_payload,
)
from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance

from .handoff import InstanceUpdateObservation


class NativeUpdateCustody:
    """Owned duplicates; consumers borrow or duplicate them, never unlock them."""

    def __init__(self, descriptors, *, request=None, token=""):
        self._descriptors = tuple(descriptors[:6])
        self._completion = descriptors[6] if len(descriptors) == 7 else None
        self._token = token
        self._binding = (
            tuple(request[key] for key in ("generation_id", "update_id", "selection_digest"))
            if request
            else None
        )
        self._takeover_sent = False
        self._takeover_state = "pending"
        self._owner = (os.getpid(), threading.get_ident())

    @property
    def descriptors(self) -> tuple[int, ...]:
        """Roles: config directory, installed lock, storage lock, control, Core, Shell."""
        if not self._descriptors or self._owner != (os.getpid(), threading.get_ident()):
            raise WebShellControlError("Native update custody is unavailable.")
        return self._descriptors

    def close(self):
        descriptors, self._descriptors = self._descriptors, ()
        if self._completion is not None:
            descriptors += (self._completion,)
            self._completion = None
        self._token = ""
        for descriptor in descriptors:
            with suppress(OSError):
                os.close(descriptor)

    def inspect_takeover(self, *, timeout_seconds=0.0) -> str:
        """Read the native completion pipe, never another control-server request."""
        _ = self.descriptors
        if type(timeout_seconds) not in {int, float} or not 0 <= timeout_seconds <= 2:
            raise WebShellControlError("Native takeover inspection timeout is invalid.")
        if self._completion is None:
            raise WebShellControlError("Native takeover completion custody is unavailable.")
        if self._takeover_state != "pending":
            return self._takeover_state
        try:
            if select.select([self._completion], [], [], timeout_seconds)[0]:
                self._takeover_state = {
                    b"\x01": "taken_over",
                    b"\x02": "service_running",
                    b"\x03": "resume_failed",
                }.get(os.read(self._completion, 2), "unconfirmed")
        except OSError as error:
            raise WebShellControlError("Native takeover inspection is unavailable.") from error
        return self._takeover_state

    def take_over(self, observation: InstanceUpdateObservation) -> None:
        """Relinquish the settled old holder once to its owning installer.

        The caller owns either completed replacement/admission or explicit
        registration retirement, plus unchanged registration and all received
        handles. This does not select a candidate,
        start a server, reopen storage admission or clear an attention hold.
        """
        directory, _, storage, _, _, _ = self.descriptors
        request = _request(observation, "take_over_custody")
        if (
            self._takeover_sent
            or not self._token
            or self.inspect_takeover() != "pending"
            or self._binding
            != tuple(request[key] for key in ("generation_id", "update_id", "selection_digest"))
        ):
            raise WebShellControlError("Native takeover is unavailable; inspect without retry.")
        for descriptor in (*self.descriptors, self._completion):
            os.fstat(descriptor)
        with borrow_native_storage_maintenance(
            observation.home, directory=directory, descriptor=storage
        ) as custody:
            custody.require(observation.home)
        self._takeover_sent = True
        try:
            _exchange(observation, "take_over_custody", transfer=False, receiver_token=self._token)
        except WebShellControlError:
            if self.inspect_takeover(timeout_seconds=2) == "taken_over":
                return
            raise
        if self.inspect_takeover(timeout_seconds=2) != "taken_over":
            raise WebShellControlError("Native takeover is unconfirmed; inspect without retry.")

    def resume_service(
        self, observation: InstanceUpdateObservation, application_intent: dict
    ) -> None:
        """Request same-PID service exec once; inspect the independent completion.

        The native holder checks the exact completed application intent and
        replacement bytes. Only the resumed service reports readiness (byte 2).
        Neither a lost socket reply nor service completion permits installer
        adoption of these duplicate descriptors.
        """
        request = _request(observation, "resume_service")
        if (
            self._takeover_sent
            or not self._token
            or self.inspect_takeover() != "pending"
            or self._binding
            != tuple(request[key] for key in ("generation_id", "update_id", "selection_digest"))
        ):
            raise WebShellControlError(
                "Native service resume is unavailable; inspect without retry."
            )
        intent = json.dumps(
            application_intent,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        if hashlib.sha256(intent).hexdigest() != observation.selection_digest:
            raise WebShellControlError("Native service resume differs from the prepared update.")
        request |= {"receiver_token": self._token, "application_intent": application_intent}
        body = json.dumps(
            request, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        if not 0 < len(body) <= 4092:
            raise WebShellControlError("Native service resume request is too large.")
        directory, _, storage, _, _, _ = self.descriptors
        with borrow_native_storage_maintenance(
            observation.home, directory=directory, descriptor=storage
        ) as custody:
            custody.require(observation.home)
        self._takeover_sent = True
        try:
            with _connect_control(observation.home, 2.0) as channel:
                channel.sendall(len(body).to_bytes(4, "big") + body)
                # Keep the peer connected while the holder authenticates it.
                # Exec closes this socket; only the separate completion pipe
                # reports a ready service. EOF is not completion evidence.
                channel.recv(1)
        except OSError as error:
            raise WebShellControlError(
                "Native service resume is unconfirmed; inspect without retry."
            ) from error

    def __enter__(self):
        _ = self.descriptors
        return self

    def _detach_for_runtime(self, home: Path) -> tuple[int, ...]:
        """Transfer ownership once to the supervisor after confirmed takeover."""
        directory, _, storage, _, _, _ = self.descriptors
        if self.inspect_takeover() != "taken_over":
            raise WebShellControlError("Native runtime takeover is not confirmed.")
        with borrow_native_storage_maintenance(
            home, directory=directory, descriptor=storage
        ) as maintenance:
            maintenance.require(home)
        descriptors, self._descriptors = self._descriptors, ()
        self.close()
        return descriptors

    def __exit__(self, *_):
        self.close()


def _request(observation, operation):
    if (
        sys.platform not in {"darwin", "linux"}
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
        expected.pop("receiver_token", None)
        if (
            set(value) != set(expected) | {"state", "descriptor_count", "receiver_token"}
            or any(value[key] != item for key, item in expected.items())
            or type(value["version"]) is not int
            or type(value["state"]) is not str
            or value["state"]
            not in {
                "retained",
                "dispatched",
                "recoverable",
                "unavailable",
                "taken_over",
                "resume_failed",
            }
            or type(value["descriptor_count"]) is not int
            or value["descriptor_count"] != len(descriptors)
            or (transfer and (value["state"] != "dispatched" or len(descriptors) != 7))
            or (not transfer and (descriptors or value["receiver_token"] != ""))
        ):
            raise WebShellControlError("Native custody response differs from this exact request.")
        if transfer:
            import fcntl

            token = value["receiver_token"]
            try:
                valid_token = type(token) is str and str(UUID(token)) == token
            except ValueError:
                valid_token = False
            if not valid_token:
                raise WebShellControlError("Native takeover correlation is invalid.")
            completion = descriptors[-1]
            if (
                not stat.S_ISFIFO(os.fstat(completion).st_mode)
                or fcntl.fcntl(completion, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
            ):
                raise WebShellControlError("Native takeover completion pipe is invalid.")
            os.set_blocking(completion, False)
            result = NativeUpdateCustody(descriptors, request=request, token=token)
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


def recover_native_update_custody(observation: InstanceUpdateObservation) -> NativeUpdateCustody:
    """Explicit repair grant once, after native proof that the old updater exited.

    The holder requires the exact prepared intent and loss of every completion
    reader. A live, unknown or reused peer identity is never treated as a timeout.
    Failure remains inspectable; this caller does not retry the recovery grant.
    """
    return _exchange(observation, "recover_custody", transfer=True)


def _exchange(observation, operation, *, transfer, receiver_token=None):
    result = None
    try:
        request = _request(observation, operation)
        if receiver_token is not None:
            request["receiver_token"] = receiver_token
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
