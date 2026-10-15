"""Disposable Windows pipe experiment. Synthetic frames only; no Core authority.

Run as an ordinary user. The parent bounds the worker; an unsettled native I/O
operation terminates only this disposable worker, never an installed runtime.
"""

from __future__ import annotations

import ctypes as c
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

U32 = c.c_uint32
I32 = c.c_int32
PTR = c.c_void_p
MAX_FRAME = 16 * 1024
INVALID = PTR(-1).value


class Attributes(c.Structure):
    _fields_ = [("size", U32), ("descriptor", PTR), ("inherit", I32)]


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", U32),
        ("offset_high", U32),
        ("event", PTR),
    ]


class TokenUser(c.Structure):
    _fields_ = [("sid", PTR), ("attributes", U32)]


class Acl(c.Structure):
    _fields_ = [
        ("revision", c.c_uint8),
        ("reserved", c.c_uint8),
        ("size", c.c_uint16),
        ("count", c.c_uint16),
        ("reserved2", c.c_uint16),
    ]


class Ace(c.Structure):
    _fields_ = [("kind", c.c_uint8), ("flags", c.c_uint8), ("size", c.c_uint16), ("mask", U32)]


class Api:
    def __init__(self):
        assert os.name == "nt" and c.sizeof(PTR) == 8
        self.k = c.WinDLL("kernel32", use_last_error=True)
        self.a = c.WinDLL("advapi32", use_last_error=True)
        out = c.POINTER(PTR)
        num = c.POINTER(U32)
        ov = c.POINTER(Overlapped)
        signatures = [
            (self.k.GetCurrentProcess, [], PTR),
            (self.k.GetCurrentThread, [], PTR),
            (self.k.GetProcessHandleCount, [PTR, num], I32),
            (self.k.CloseHandle, [PTR], I32),
            (self.k.LocalFree, [PTR], PTR),
            (self.k.OpenProcess, [U32, I32, U32], PTR),
            (self.k.GetNamedPipeClientProcessId, [PTR, num], I32),
            (self.k.GetNamedPipeServerProcessId, [PTR, num], I32),
            (
                self.k.CreateNamedPipeW,
                [c.c_wchar_p, U32, U32, U32, U32, U32, U32, c.POINTER(Attributes)],
                PTR,
            ),
            (self.k.CreateFileW, [c.c_wchar_p, U32, U32, PTR, U32, U32, PTR], PTR),
            (self.k.ConnectNamedPipe, [PTR, ov], I32),
            (self.k.DisconnectNamedPipe, [PTR], I32),
            (self.k.ReadFile, [PTR, PTR, U32, num, ov], I32),
            (self.k.WriteFile, [PTR, PTR, U32, num, ov], I32),
            (self.k.CreateEventW, [PTR, I32, I32, c.c_wchar_p], PTR),
            (self.k.WaitForSingleObject, [PTR, U32], U32),
            (self.k.GetOverlappedResult, [PTR, ov, num, I32], I32),
            (self.k.CancelIoEx, [PTR, ov], I32),
            (self.a.OpenProcessToken, [PTR, U32, out], I32),
            (self.a.OpenThreadToken, [PTR, U32, I32, out], I32),
            (self.a.GetTokenInformation, [PTR, I32, PTR, U32, num], I32),
            (self.a.IsValidSid, [PTR], I32),
            (self.a.GetLengthSid, [PTR], U32),
            (self.a.ConvertSidToStringSidW, [PTR, out], I32),
            (
                self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW,
                [c.c_wchar_p, U32, out, num],
                I32,
            ),
            (self.a.GetSecurityInfo, [PTR, I32, U32, out, out, out, out, out], U32),
            (self.a.GetSecurityDescriptorControl, [PTR, c.POINTER(c.c_uint16), num], I32),
            (self.a.GetAce, [PTR, U32, out], I32),
            (self.a.ImpersonateAnonymousToken, [PTR], I32),
            (self.a.ImpersonateNamedPipeClient, [PTR], I32),
            (self.a.RevertToSelf, [], I32),
        ]
        for function, args, result in signatures:
            function.argtypes, function.restype = args, result
        self.no_impersonation()
        self.user = self.process_user(self.k.GetCurrentProcess())

    def check(self, result):
        if not result:
            raise OSError(c.get_last_error(), "native probe operation failed")
        return result

    def close(self, handle):
        self.check(self.k.CloseHandle(handle))

    def no_impersonation(self):
        token = PTR()
        if self.a.OpenThreadToken(self.k.GetCurrentThread(), 8, True, c.byref(token)):
            self.close(token)
            raise AssertionError("Impersonated test thread")
        assert c.get_last_error() == 1008

    def sid(self, pointer):
        self.check(self.a.IsValidSid(pointer))
        assert 8 <= self.a.GetLengthSid(pointer) <= 68
        text = PTR()
        self.check(self.a.ConvertSidToStringSidW(pointer, c.byref(text)))
        try:
            return c.wstring_at(text)
        finally:
            assert not self.k.LocalFree(text)

    def process_user(self, process):
        token, size = PTR(), U32()
        self.check(self.a.OpenProcessToken(process, 8, c.byref(token)))
        try:
            assert not self.a.GetTokenInformation(token, 1, None, 0, c.byref(size))
            assert c.get_last_error() == 122 and c.sizeof(TokenUser) <= size.value <= 65536
            buffer = c.create_string_buffer(size.value)
            self.check(self.a.GetTokenInformation(token, 1, buffer, len(buffer), c.byref(size)))
            user = TokenUser.from_buffer(buffer)
            assert c.addressof(buffer) <= user.sid <= c.addressof(buffer) + size.value - 8
            assert user.sid + self.a.GetLengthSid(user.sid) <= c.addressof(buffer) + size.value
            return self.sid(user.sid)
        finally:
            self.close(token)

    def address(self, name):
        assert re.fullmatch(r"branespace-rd-control-[0-9a-f]{32}", name)
        return "\\\\.\\pipe\\" + name

    def server(self, name, instances=1):
        self.no_impersonation()
        descriptor = PTR()
        self.check(
            self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                f"O:{self.user}D:P(A;;0x001f01ff;;;{self.user})", 1, c.byref(descriptor), None
            )
        )
        try:
            attributes = Attributes(c.sizeof(Attributes), descriptor, False)
            handle = self.k.CreateNamedPipeW(
                self.address(name),
                0x40080003,
                8,
                instances,
                MAX_FRAME + 4,
                MAX_FRAME + 4,
                2000,
                c.byref(attributes),
            )
            if handle == INVALID:
                raise OSError(c.get_last_error(), "pipe creation refused")
            return handle
        finally:
            assert not self.k.LocalFree(descriptor)

    def client(self, name):
        # Read/write data + READ_CONTROL + SYNCHRONIZE; no create-instance right.
        # SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS prevents impersonation authority.
        handle = self.k.CreateFileW(self.address(name), 0x120003, 0, None, 3, 0x40100000, None)
        if handle == INVALID:
            raise OSError(c.get_last_error(), "pipe connection refused")
        return handle

    def descriptor(self, handle):
        owner, acl, descriptor = PTR(), PTR(), PTR()
        error = self.a.GetSecurityInfo(
            handle, 1, 5, c.byref(owner), None, c.byref(acl), None, c.byref(descriptor)
        )
        assert error == 0 and descriptor.value
        try:
            control, revision = c.c_uint16(), U32()
            self.check(
                self.a.GetSecurityDescriptorControl(descriptor, c.byref(control), c.byref(revision))
            )
            assert control.value & 0x1004 == 0x1004
            assert owner.value and self.sid(owner) == self.user
            assert acl.value and Acl.from_address(acl.value).count == 1
            ace_ptr = PTR()
            self.check(self.a.GetAce(acl, 0, c.byref(ace_ptr)))
            ace = Ace.from_address(ace_ptr.value)
            assert (ace.kind, ace.flags, ace.mask) == (0, 0, 0x1F01FF)
            assert self.sid(ace_ptr.value + 8) == self.user
        finally:
            assert not self.k.LocalFree(descriptor)

    def peer(self, handle, *, server):
        self.no_impersonation()
        identify = (
            self.k.GetNamedPipeClientProcessId if server else self.k.GetNamedPipeServerProcessId
        )
        pid, again = U32(), U32()
        self.check(identify(handle, c.byref(pid)))
        assert pid.value > 0
        process = self.check(self.k.OpenProcess(0x101000, False, pid.value))
        try:
            assert self.process_user(process) == self.user
            self.check(identify(handle, c.byref(again)))
            assert again.value == pid.value and self.k.WaitForSingleObject(process, 0) == 258
        finally:
            self.close(process)

    def require_anonymous_client_token(self, handle):
        # A server may impersonate only an anonymous token, never the client's user.
        if not self.a.ImpersonateNamedPipeClient(handle):
            assert c.get_last_error() == 1368
            self.no_impersonation()
            return
        try:
            token = PTR()
            if not self.a.OpenThreadToken(self.k.GetCurrentThread(), 8, True, c.byref(token)):
                assert c.get_last_error() == 1347
            else:
                try:
                    level, size = U32(), U32()
                    self.check(
                        self.a.GetTokenInformation(
                            token, 9, c.byref(level), c.sizeof(level), c.byref(size)
                        )
                    )
                    assert level.value == 0
                finally:
                    self.close(token)
        finally:
            self.check(self.a.RevertToSelf())
        self.no_impersonation()

    def io(self, handle, operation, value=0, *, timeout=2.0):
        event = self.check(self.k.CreateEventW(None, True, False, None))
        overlapped = Overlapped(event=event)
        count = U32()
        buffer = c.create_string_buffer(value if isinstance(value, bytes) else max(1, value))
        try:
            if operation == "connect":
                accepted = self.k.ConnectNamedPipe(handle, c.byref(overlapped))
            else:
                function = self.k.WriteFile if operation == "write" else self.k.ReadFile
                length = len(value) if isinstance(value, bytes) else value
                accepted = function(handle, buffer, length, c.byref(count), c.byref(overlapped))
            if not accepted:
                error = c.get_last_error()
                if operation == "connect" and error == 535:
                    return b""
                if error != 997:
                    raise OSError(error, "pipe I/O refused")
                observed = self.k.WaitForSingleObject(event, max(1, int(timeout * 1000)))
                if observed != 0:
                    self.k.CancelIoEx(handle, c.byref(overlapped))
                    # Never free a still-pending OVERLAPPED or buffer. Only this
                    # disposable worker exits on an unsettled cancellation.
                    if self.k.WaitForSingleObject(event, 1000) != 0:
                        print(json.dumps({"fatal": "cancellation_unsettled"}), flush=True)
                        os._exit(71)
                    settled = self.k.GetOverlappedResult(
                        handle, c.byref(overlapped), c.byref(count), False
                    )
                    assert settled or c.get_last_error() == 995
                    raise TimeoutError("bounded native I/O deadline")
            self.check(
                self.k.GetOverlappedResult(handle, c.byref(overlapped), c.byref(count), False)
            )
            if operation == "write":
                assert count.value == len(value)
                return b""
            return buffer.raw[: count.value]
        finally:
            self.close(event)

    def handles(self):
        count = U32()
        self.check(self.k.GetProcessHandleCount(self.k.GetCurrentProcess(), c.byref(count)))
        return count.value


def frame(value):
    raw = json.dumps(value, separators=(",", ":"), sort_keys=True).encode("ascii")
    assert 0 < len(raw) <= MAX_FRAME
    return struct.pack(">I", len(raw)) + raw


def receive(api, handle):
    deadline = time.monotonic() + 2.0

    def exact(size):
        chunks = []
        while size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("frame deadline")
            chunk = api.io(handle, "read", size, timeout=remaining)
            assert chunk
            chunks.append(chunk)
            size -= len(chunk)
        return b"".join(chunks)

    (size,) = struct.unpack(">I", exact(4))
    if not 0 < size <= MAX_FRAME:
        raise ValueError("oversized frame")
    return json.loads(exact(size))


def child(name, mode):
    api = Api()
    handle = api.client(name)
    try:
        api.descriptor(handle)
        api.peer(handle, server=False)
        if mode == "oversize":
            api.io(handle, "write", struct.pack(">I", MAX_FRAME + 1))
            time.sleep(0.2)
        elif mode == "stall":
            time.sleep(0.5)
        else:
            api.io(handle, "write", frame({"operation": "status", "synthetic": True}))
            assert receive(api, handle) == {"state": "ok", "synthetic": True}
            api.io(handle, "write", b"!")
        print(json.dumps({"client_peer_verified": True, "mode": mode}), flush=True)
    finally:
        api.close(handle)


def worker(output):
    api = Api()
    name = "branespace-rd-control-" + uuid4().hex
    handle = api.server(name)
    result = {
        "mode": "R&D",
        "release_qualified": False,
        "publication_eligible": False,
        "synthetic_frames_only": True,
        "checks": [],
    }

    def record(check):
        result["checks"].append(check)
        print(json.dumps({"check": check}), flush=True)

    try:
        api.descriptor(handle)
        record("explicit-current-user-only-protected-descriptor")
        try:
            duplicate = api.server(name)
        except OSError as error:
            assert error.errno in {5, 231}
        else:
            api.close(duplicate)
            raise AssertionError("conflicting first instance accepted")
        record("conflicting-first-server-refused")
        two_name = "branespace-rd-control-" + uuid4().hex
        two = api.server(two_name, instances=2)
        try:
            try:
                extra = api.server(two_name, instances=2)
            except OSError as error:
                assert error.errno == 5
            else:
                api.close(extra)
                raise AssertionError("first-instance exclusion failed with spare capacity")
        finally:
            api.close(two)
        record("first-instance-refusal-independent-of-instance-limit")
        api.check(api.a.ImpersonateAnonymousToken(api.k.GetCurrentThread()))
        try:
            try:
                anonymous = api.client(name)
            except OSError as error:
                assert error.errno == 5
            else:
                api.close(anonymous)
                raise AssertionError("anonymous connection accepted")
        finally:
            api.check(api.a.RevertToSelf())
        record("anonymous-client-refused")
        before = api.handles()
        for _ in range(8):
            try:
                api.io(handle, "connect", timeout=0.05)
            except TimeoutError:
                pass
            else:
                raise AssertionError("idle accept unexpectedly connected")
        assert api.handles() == before
        record("eight-idle-accept-timeouts-cancelled-without-handle-growth")
        for mode in ("roundtrip", "oversize", "stall", "roundtrip"):
            process = subprocess.Popen(
                [sys.executable, "-I", "-B", __file__, "client", name, mode],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                api.io(handle, "connect")
                api.peer(handle, server=True)
                if mode == "stall":
                    try:
                        api.io(handle, "read", 4, timeout=0.05)
                    except TimeoutError:
                        pass
                    else:
                        raise AssertionError("stalled request did not time out")
                elif mode == "oversize":
                    try:
                        receive(api, handle)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("oversized request accepted")
                else:
                    assert receive(api, handle) == {"operation": "status", "synthetic": True}
                    api.require_anonymous_client_token(handle)
                    record("client-confers-no-impersonation-authority")
                    api.io(handle, "write", frame({"state": "ok", "synthetic": True}))
                    assert api.io(handle, "read", 1) == b"!"
                stdout, stderr = process.communicate(timeout=5)
                assert process.returncode == 0, stderr.decode("utf-8", errors="replace")
                assert json.loads(stdout)["client_peer_verified"]
                record(mode + "-peer-verified-and-settled")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                process.stdout.close()
                process.stderr.close()
                api.check(api.k.DisconnectNamedPipe(handle))
        result["outcome"] = "passed"
    except BaseException as error:
        import traceback

        result.update(
            outcome="failed",
            error_type=type(error).__name__,
            error=str(error),
            traceback=traceback.format_exc(),
        )
        raise
    finally:
        api.close(handle)
        Path(output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps({"outcome": result["outcome"], "checks": len(result["checks"])}), flush=True
        )


if __name__ == "__main__":
    if sys.argv[1] == "client":
        child(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "worker":
        worker(sys.argv[2])
    else:
        assert sys.argv[1] == "run"
        completed = subprocess.run(
            [sys.executable, "-I", "-B", __file__, "worker", sys.argv[2]], timeout=45
        )
        raise SystemExit(completed.returncode)
