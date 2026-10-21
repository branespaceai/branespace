"""Current-user named-pipe peers and explicit DACLs, without impersonation.

No native library or process credential is accessed at import. These local
mechanisms belong to the installed supervisor, not a kernel capability.
"""

from __future__ import annotations

import ctypes as c
from contextlib import contextmanager

U32 = c.c_uint32
I32 = c.c_int32
PTR = c.c_void_p
PIPE_ACCESS = 0x1F01FF
_ERROR = "Windows runtime-control identity could not be verified."


class Attributes(c.Structure):
    _fields_ = [("size", U32), ("descriptor", PTR), ("inherit", I32)]


class _TokenUser(c.Structure):
    _fields_ = [("sid", PTR), ("attributes", U32)]


class _Acl(c.Structure):
    _fields_ = [
        ("revision", c.c_uint8),
        ("reserved", c.c_uint8),
        ("size", c.c_uint16),
        ("count", c.c_uint16),
        ("reserved2", c.c_uint16),
    ]


class _Ace(c.Structure):
    _fields_ = [
        ("kind", c.c_uint8),
        ("flags", c.c_uint8),
        ("size", c.c_uint16),
        ("mask", U32),
    ]


class WindowsControlSecurity:
    def __init__(self, kernel, security):
        self.kernel, self.security = kernel, security
        out, num = c.POINTER(PTR), c.POINTER(U32)
        signatures = (
            (kernel.GetCurrentProcess, [], PTR),
            (kernel.GetCurrentThread, [], PTR),
            (kernel.OpenProcess, [U32, I32, U32], PTR),
            (kernel.GetNamedPipeClientProcessId, [PTR, num], I32),
            (kernel.GetNamedPipeServerProcessId, [PTR, num], I32),
            (security.OpenProcessToken, [PTR, U32, out], I32),
            (security.OpenThreadToken, [PTR, U32, I32, out], I32),
            (security.GetTokenInformation, [PTR, I32, PTR, U32, num], I32),
            (security.IsValidSid, [PTR], I32),
            (security.GetLengthSid, [PTR], U32),
            (security.ConvertSidToStringSidW, [PTR, out], I32),
            (
                security.ConvertStringSecurityDescriptorToSecurityDescriptorW,
                [c.c_wchar_p, U32, out, num],
                I32,
            ),
            (security.GetSecurityInfo, [PTR, I32, U32, out, out, out, out, out], U32),
            (security.GetSecurityDescriptorControl, [PTR, c.POINTER(c.c_uint16), num], I32),
            (security.GetSecurityDescriptorLength, [PTR], U32),
            (security.GetAce, [PTR, U32, out], I32),
        )
        for function, args, result in signatures:
            function.argtypes, function.restype = args, result
        self.require_process_principal()
        self.user = self.process_user(kernel.GetCurrentProcess())

    @staticmethod
    def check(result):
        if not result:
            raise OSError(c.get_last_error(), _ERROR)
        return result

    def require_process_principal(self):
        token = PTR()
        if self.security.OpenThreadToken(self.kernel.GetCurrentThread(), 8, True, c.byref(token)):
            self.check(self.kernel.CloseHandle(token))
            raise OSError(_ERROR)
        if c.get_last_error() != 1008:  # ERROR_NO_TOKEN
            raise OSError(_ERROR)

    def sid(self, pointer, *, limit=68):
        self.check(self.security.IsValidSid(pointer))
        if not 8 <= self.security.GetLengthSid(pointer) <= min(68, limit):
            raise OSError(_ERROR)
        text = PTR()
        self.check(self.security.ConvertSidToStringSidW(pointer, c.byref(text)))
        try:
            if not text.value:
                raise OSError(_ERROR)
            return c.wstring_at(text)
        finally:
            if self.kernel.LocalFree(text):
                raise OSError(_ERROR)

    def process_user(self, process):
        token, size = PTR(), U32()
        self.check(self.security.OpenProcessToken(process, 8, c.byref(token)))
        try:
            if (
                self.security.GetTokenInformation(token, 1, None, 0, c.byref(size))
                or c.get_last_error() != 122
            ):
                raise OSError(_ERROR)
            if not c.sizeof(_TokenUser) <= size.value <= 65536:
                raise OSError(_ERROR)
            buffer = c.create_string_buffer(size.value)
            self.check(
                self.security.GetTokenInformation(token, 1, buffer, len(buffer), c.byref(size))
            )
            if not c.sizeof(_TokenUser) <= size.value <= len(buffer):
                raise OSError(_ERROR)
            user = _TokenUser.from_buffer(buffer)
            lower = c.addressof(buffer)
            if not user.sid or not lower <= user.sid <= lower + size.value - 8:
                raise OSError(_ERROR)
            self.check(self.security.IsValidSid(user.sid))
            if (
                not 8
                <= self.security.GetLengthSid(user.sid)
                <= min(68, lower + size.value - user.sid)
            ):
                raise OSError(_ERROR)
            return self.sid(user.sid)
        finally:
            self.check(self.kernel.CloseHandle(token))

    @contextmanager
    def descriptor(self):
        self.require_process_principal()
        pointer = PTR()
        self.check(
            self.security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                f"O:{self.user}D:P(A;;0x{PIPE_ACCESS:x};;;{self.user})",
                1,
                c.byref(pointer),
                None,
            )
        )
        try:
            if not pointer.value:
                raise OSError(_ERROR)
            yield Attributes(c.sizeof(Attributes), pointer, False)
        finally:
            if self.kernel.LocalFree(pointer):
                raise OSError(_ERROR)

    def inspect_descriptor(self, handle):
        owner, acl, descriptor = PTR(), PTR(), PTR()
        error = self.security.GetSecurityInfo(
            handle,
            1,
            5,
            c.byref(owner),
            None,
            c.byref(acl),
            None,
            c.byref(descriptor),
        )
        if error or not descriptor.value:
            raise OSError(_ERROR)
        try:
            length = self.security.GetSecurityDescriptorLength(descriptor)
            if not 20 <= length <= 65536:
                raise OSError(_ERROR)
            lower, upper = descriptor.value, descriptor.value + length
            if (
                not owner.value
                or not lower <= owner.value <= upper - 8
                or not acl.value
                or not lower <= acl.value <= upper - c.sizeof(_Acl)
            ):
                raise OSError(_ERROR)
            control, revision = c.c_uint16(), U32()
            self.check(
                self.security.GetSecurityDescriptorControl(
                    descriptor, c.byref(control), c.byref(revision)
                )
            )
            if (
                control.value & 0x1004 != 0x1004
                or self.sid(owner, limit=upper - owner.value) != self.user
            ):
                raise OSError(_ERROR)
            header = _Acl.from_address(acl.value)
            if header.count != 1 or not c.sizeof(_Acl) <= header.size <= upper - acl.value:
                raise OSError(_ERROR)
            pointer = PTR()
            self.check(self.security.GetAce(acl, 0, c.byref(pointer)))
            if not pointer.value or not acl.value <= pointer.value <= acl.value + header.size - 16:
                raise OSError(_ERROR)
            ace = _Ace.from_address(pointer.value)
            if (ace.kind, ace.flags, ace.mask) != (
                0,
                0,
                PIPE_ACCESS,
            ) or not 16 <= ace.size <= acl.value + header.size - pointer.value:
                raise OSError(_ERROR)
            if self.sid(pointer.value + 8, limit=ace.size - 8) != self.user:
                raise OSError(_ERROR)
        finally:
            if self.kernel.LocalFree(descriptor):
                raise OSError(_ERROR)

    def require_peer(self, handle, *, server):
        with self.peer_process(handle, server=server):
            pass

    @contextmanager
    def peer_process(self, handle, *, server):
        """Retain the OS-identified live peer while duplicating resources to it."""
        self.require_process_principal()
        identify = (
            self.kernel.GetNamedPipeClientProcessId
            if server
            else self.kernel.GetNamedPipeServerProcessId
        )
        pid, again = U32(), U32()
        self.check(identify(handle, c.byref(pid)))
        if not pid.value:
            raise OSError(_ERROR)
        # Keep the queried process alive as an object while checking its token
        # and the pipe's OS-reported PID again; a caller-supplied PID is never used.
        process = self.check(self.kernel.OpenProcess(0x101000, False, pid.value))
        try:
            if self.process_user(process) != self.user:
                raise OSError(_ERROR)
            self.check(identify(handle, c.byref(again)))
            if again.value != pid.value or self.kernel.WaitForSingleObject(process, 0) != 258:
                raise OSError(_ERROR)
            yield pid.value
            self.require_process_principal()
            self.check(identify(handle, c.byref(again)))
            if again.value != pid.value or self.kernel.WaitForSingleObject(process, 0) != 258:
                raise OSError(_ERROR)
        finally:
            self.check(self.kernel.CloseHandle(process))

    @contextmanager
    def peer_exit(self, handle):
        """Retain the verified server process for a later exit observation.

        Unlike a liveness check, successful observation expects this same process
        to exit. Retaining its OS object prevents PID reuse from becoming proof.
        """
        import math
        import threading

        self.require_process_principal()
        pid, again = U32(), U32()
        identify = self.kernel.GetNamedPipeServerProcessId
        self.check(identify(handle, c.byref(pid)))
        if not pid.value:
            raise OSError(_ERROR)
        process = self.check(self.kernel.OpenProcess(0x101000, False, pid.value))
        owner, active = threading.get_ident(), True
        try:
            self.check(identify(handle, c.byref(again)))
            if (
                pid.value != again.value
                or self.process_user(process) != self.user
                or self.kernel.WaitForSingleObject(process, 0) != 258
            ):
                raise OSError(_ERROR)

            def wait(seconds):
                if (
                    not active
                    or threading.get_ident() != owner
                    or type(seconds) not in {int, float}
                    or not math.isfinite(seconds)
                    or not 0 < seconds <= 30
                ):
                    raise OSError(_ERROR)
                self.require_process_principal()
                result = self.kernel.WaitForSingleObject(process, math.ceil(seconds * 1000))
                if result not in {0, 258}:
                    raise OSError(_ERROR)
                return result == 0

            yield wait
        finally:
            active = False
            self.check(self.kernel.CloseHandle(process))
