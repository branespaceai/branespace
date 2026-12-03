"""Check the actual installed native PyCA binding, with public RFC and NIST vectors."""

import hashlib
import json
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
import struct
import subprocess
import sys
import sysconfig

from cryptography import x509
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.backends.openssl.backend import backend
from cryptography.hazmat.bindings import _rust
from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def pe_machine(path):
    with Path(path).open("rb") as f:
        assert f.read(2) == b"MZ"
        f.seek(0x3C)
        offset = struct.unpack("<I", f.read(4))[0]
        f.seek(offset)
        assert f.read(4) == b"PE\x00\x00"
        return struct.unpack("<H", f.read(2))[0]


def verify_vectors():
    mac = hmac.HMAC(b"\x0b" * 20, hashes.SHA256())
    mac.update(b"Hi There")
    assert (
        mac.finalize().hex() == "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )
    cipher = AESGCM(bytes(16))
    sealed = cipher.encrypt(bytes(12), bytes(16), b"")
    assert sealed.hex() == "0388dace60b6a392f328c2b971b2fe78ab6e47d42cec13bdf53a67b21257bddf"
    assert cipher.decrypt(bytes(12), sealed, b"") == bytes(16)
    try:
        cipher.decrypt(bytes(12), sealed[:-1] + bytes([sealed[-1] ^ 1]), b"")
    except InvalidTag:
        pass
    else:
        raise AssertionError("modified GCM tag accepted")
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    key = Ed25519PrivateKey.from_private_bytes(seed)
    sig = key.sign(b"")
    public = key.public_key()
    assert sig.hex() == (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    public.verify(sig, b"")
    try:
        public.verify(sig, b"changed")
    except InvalidSignature:
        pass
    else:
        raise AssertionError("modified Ed25519 input accepted")
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "local QA")])
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2027, 1, 1, tzinfo=UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(public)
        .serial_number(1)
        .not_valid_before(start)
        .not_valid_after(end)
        .sign(key, None)
    )
    public.verify(cert.signature, cert.tbs_certificate_bytes)


def main():
    assert sysconfig.get_platform() == "win-arm64" and pe_machine(sys.executable) == 0xAA64
    assert version("cryptography") == "46.0.7" and pe_machine(_rust.__file__) == 0xAA64
    built = backend._ffi.string(backend._lib.OPENSSL_VERSION_TEXT).decode("ascii")
    loaded = backend.openssl_version_text()
    assert loaded.startswith("OpenSSL 3.5.10 ") and built == loaded
    deps = subprocess.check_output(
        ["dumpbin.exe", "/nologo", "/dependents", _rust.__file__], text=True, errors="replace"
    )
    assert ".dll" in deps.lower() and not any(
        word in deps.lower() for word in ("libssl", "libcrypto", "ssleay", "libeay")
    )
    verify_vectors()
    outcome = {
        "cryptography": version("cryptography"),
        "cffi": version("cffi"),
        "openssl": loaded,
        "rustBindingMachine": "ARM64",
        "externalOpenSslDll": False,
        "rfc4231": True,
        "nistGcm": True,
        "rfc8032": True,
        "modifiedGcmRefused": True,
        "modifiedSignatureRefused": True,
        "x509": True,
        "python": sys.version.split()[0],
        "platform": sysconfig.get_platform(),
        "bindingSha256": hashlib.sha256(Path(_rust.__file__).read_bytes()).hexdigest(),
    }
    print(json.dumps(outcome, sort_keys=True))
    Path(sys.argv[1]).write_text(json.dumps(outcome, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
