"""Verify that the current CPython process is native to its Windows host."""

import ctypes
import sysconfig

_MACHINES = {0x8664: ("x86_64", "win-amd64"), 0xAA64: ("arm64", "win-arm64")}


class _ModuleInfo(ctypes.Structure):
    _fields_ = [
        ("base", ctypes.c_void_p),
        ("size", ctypes.c_uint32),
        ("entry_point", ctypes.c_void_p),
    ]


def _process_image_machine(kernel, process) -> int:
    """Read only the DOS and PE32+ headers from the current mapped executable."""
    handle = ctypes.c_void_p
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = handle
    kernel.K32GetModuleInformation.argtypes = [
        handle,
        handle,
        ctypes.POINTER(_ModuleInfo),
        ctypes.c_uint32,
    ]
    kernel.K32GetModuleInformation.restype = ctypes.c_int
    kernel.ReadProcessMemory.argtypes = [
        handle,
        handle,
        handle,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel.ReadProcessMemory.restype = ctypes.c_int
    module = kernel.GetModuleHandleW(None)
    info = _ModuleInfo()
    if (
        not module
        or not kernel.K32GetModuleInformation(
            process, module, ctypes.byref(info), ctypes.sizeof(info)
        )
        or info.base != module
    ):
        return 0

    def read(offset: int, size: int) -> bytes:
        if not 0 <= offset <= info.size - size:
            return b""
        buffer = ctypes.create_string_buffer(size)
        received = ctypes.c_size_t()
        if not kernel.ReadProcessMemory(
            process, module + offset, buffer, size, ctypes.byref(received)
        ):
            return b""
        return buffer.raw if received.value == size else b""

    dos = read(0, 64)
    pe_offset = int.from_bytes(dos[60:64], "little")
    if dos[:2] != b"MZ" or pe_offset < 64:
        return 0
    # Signature, COFF header and the 240-byte optional header of the PE32+ executable.
    nt = read(pe_offset, 264)
    flags = int.from_bytes(nt[22:24], "little")
    if (
        nt[:4] != b"PE\0\0"
        or not 1 <= int.from_bytes(nt[6:8], "little") <= 96
        or int.from_bytes(nt[20:22], "little") != 240
        or not flags & 0x0002  # IMAGE_FILE_EXECUTABLE_IMAGE
        or flags & 0x2000  # IMAGE_FILE_DLL
        or nt[24:26] != b"\x0b\x02"  # PE32+
    ):
        return 0
    return int.from_bytes(nt[4:6], "little")


def native_windows_architecture(kernel) -> str:
    """Return a canonical architecture only for a matching OS, image and CPython ABI."""
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    machine_pointer = ctypes.POINTER(ctypes.c_ushort)
    kernel.IsWow64Process2.argtypes = [ctypes.c_void_p, machine_pointer, machine_pointer]
    kernel.IsWow64Process2.restype = ctypes.c_int
    process = kernel.GetCurrentProcess()
    wow, native = ctypes.c_ushort(), ctypes.c_ushort()
    if (
        not process
        or not kernel.IsWow64Process2(process, ctypes.byref(wow), ctypes.byref(native))
        or wow.value
    ):
        return ""
    target = _MACHINES.get(native.value)
    # An emulated AMD64 executable on Windows 11 Arm can report a zero WOW machine.
    # On Windows, CPython's platform tag comes from the interpreter build itself.
    if target is None or sysconfig.get_platform() != target[1]:
        return ""
    return target[0] if _process_image_machine(kernel, process) == native.value else ""
