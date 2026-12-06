"""Model the bounded Win32 reads of the current executable in host identity tests."""

import ctypes
import struct
from types import SimpleNamespace
from unittest.mock import Mock


def executable_header(machine):
    image = bytearray(512)
    nt_offset = 128
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 60, nt_offset)
    struct.pack_into("<4sHHIIIHHH", image, nt_offset, b"PE\0\0", machine, 3, 0, 0, 0, 240, 2, 0x20B)
    return image


def windows_machine_api(*, process=0, native=0x8664, success=True, image=None):
    image = executable_header(native) if image is None else image
    base = 0x140000000

    def observe(_process, process_result, native_result):
        process_result._obj.value = process
        native_result._obj.value = native
        return int(success)

    def module_info(_process, module, result, _size):
        if module != base:
            return 0
        result._obj.base = base
        result._obj.size = len(image)
        return 1

    def read(_process, address, buffer, length, received):
        offset = address - base
        if not 0 <= offset <= len(image) - length:
            return 0
        ctypes.memmove(buffer, bytes(image[offset : offset + length]), length)
        received._obj.value = length
        return 1

    return SimpleNamespace(
        GetCurrentProcess=Mock(return_value=-1),
        IsWow64Process2=Mock(side_effect=observe),
        GetModuleHandleW=Mock(return_value=base),
        K32GetModuleInformation=Mock(side_effect=module_info),
        ReadProcessMemory=Mock(side_effect=read),
    )
