"""Exercise the installed binary through a disposable loopback PostgreSQL protocol peer."""

import ctypes
import hashlib
import importlib.metadata
import json
import socket
import struct
import subprocess
import sys
import sysconfig
from pathlib import Path


def require(condition, label):
    if not condition:
        raise ValueError(label)


def receive(sock, size):
    result = bytearray()
    while len(result) < size:
        data = sock.recv(size - len(result))
        require(data, "unexpected peer close")
        result.extend(data)
    return bytes(result)


def packet(sock):
    (length,) = struct.unpack("!I", receive(sock, 4))
    require(4 <= length <= 8192, "invalid packet size")
    return receive(sock, length - 4)


def message(tag, payload):
    return tag + struct.pack("!I", 4 + len(payload)) + payload


def serve():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(12)
        print(listener.getsockname()[1], flush=True)
        sock, _ = listener.accept()
        with sock:
            sock.settimeout(8)
            startup = packet(sock)
            params = startup[4:-1].split(b"\0")
            require(params.pop() == b"", "invalid startup terminator")
            seen = dict(zip(params[::2], params[1::2], strict=True))
            require(
                startup[:2] == b"\0\x03"
                and seen.get(b"user") == b"fixture"
                and seen.get(b"database") == b"fixture",
                "unexpected startup",
            )
            sock.sendall(
                message(b"R", struct.pack("!I", 0))
                + message(b"S", b"server_version\x0018.4\0")
                + message(b"S", b"client_encoding\x00UTF8\0")
                + message(b"Z", b"I")
            )
            require(
                receive(sock, 1) == b"Q" and packet(sock) == b"select 42\0", "unexpected request"
            )
            field = struct.pack("!h", 1) + b"answer\0" + struct.pack("!IhIhih", 0, 0, 23, 4, -1, 0)
            sock.sendall(
                message(b"T", field)
                + message(b"D", struct.pack("!hi", 1, 2) + b"42")
                + message(b"C", b"SELECT 1\0")
                + message(b"Z", b"I")
            )
            require(
                receive(sock, 1) == b"X" and packet(sock) == b"",
                "connection did not close normally",
            )


def loopback(pq):
    # PQconnectdb() may hold the GIL. Run the synthetic peer in a separate process.
    with subprocess.Popen(
        [sys.executable, "-I", "-B", __file__, "--peer"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
    ) as peer:
        try:
            port = int(peer.stdout.readline())
            require(0 < port < 65536, "invalid loopback port")
            connection = pq.PGconn.connect(
                (
                    f"host=127.0.0.1 port={port} user=fixture dbname=fixture "
                    "connect_timeout=3 sslmode=disable gssencmode=disable"
                ).encode()
            )
            try:
                require(
                    connection.status == pq.ConnStatus.OK,
                    "libpq could not establish the synthetic protocol session",
                )
                result = connection.exec_(b"select 42")
                require(
                    result.status == pq.ExecStatus.TUPLES_OK
                    and result.ntuples == 1
                    and result.nfields == 1
                    and result.get_value(0, 0) == b"42",
                    "query response mismatch",
                )
            finally:
                connection.finish()
            require(peer.wait(timeout=8) == 0, "synthetic peer failed")
        finally:
            if peer.poll() is None:
                peer.kill()


def loaded_libpq():
    from ctypes import wintypes

    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    handle = ctypes.c_void_p(-1)
    modules = (wintypes.HMODULE * 2048)()
    nbytes = wintypes.DWORD()
    enum = psapi.EnumProcessModules
    enum.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.HMODULE),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    enum.restype = wintypes.BOOL
    require(
        enum(handle, modules, ctypes.sizeof(modules), ctypes.byref(nbytes))
        and 0 < nbytes.value <= ctypes.sizeof(modules),
        "module inspection failed",
    )
    filename = psapi.GetModuleFileNameExW
    filename.argtypes = (wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    filename.restype = wintypes.DWORD
    result = []
    for module in modules[: nbytes.value // ctypes.sizeof(wintypes.HMODULE)]:
        buf = ctypes.create_unicode_buffer(32768)
        size = filename(handle, module, buf, len(buf))
        require(0 < size < len(buf), "module name unavailable")
        path = Path(buf.value)
        if path.name.lower().startswith("libpq") and path.suffix.lower() == ".dll":
            result.append(path.resolve())
    require(
        len(result) == 1
        and result[0].is_relative_to(Path(sysconfig.get_path("purelib")).resolve()),
        "libpq loaded outside the isolated wheel",
    )
    return hashlib.sha256(result[0].read_bytes()).hexdigest()


if __name__ == "__main__" and sys.argv[1:] == ["--peer"]:
    serve()
elif __name__ == "__main__":
    from psycopg import pq

    # The binary distribution requires its owning driver to load first.
    import psycopg_binary

    require(
        sys.platform == "win32" and sysconfig.get_platform() == "win-arm64", "wrong interpreter"
    )
    require(
        importlib.metadata.version("psycopg")
        == importlib.metadata.version("psycopg-binary")
        == "3.3.6"
        and pq.__impl__ == "binary"
        and pq.version() == 180004,
        "driver/library identity mismatch",
    )
    require(
        Path(psycopg_binary.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),
        "driver outside installed environment",
    )
    loopback(pq)
    digest = loaded_libpq()
    Path(sys.argv[1]).write_text(
        json.dumps(
            {
                "driver": "3.3.6",
                "binary": True,
                "libpq": pq.version(),
                "loadedLibpqSha256": digest,
                "loopbackProtocol": "PostgreSQL v3 synthetic peer",
                "returnedScalar": 42,
                "connections": 1,
                "closed": True,
            },
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )
