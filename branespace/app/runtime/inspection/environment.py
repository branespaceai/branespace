from __future__ import annotations

import ssl
import sys
from collections.abc import Sequence

from branespace.app.runtime.desktop.tls import client_ca_file

REQUIRED_PYTHON_MAJOR = 3
REQUIRED_PYTHON_MINOR = 14
REQUIRED_PYTHON_SERIES = f"{REQUIRED_PYTHON_MAJOR}.{REQUIRED_PYTHON_MINOR}"


def is_supported_python(version_info: Sequence[int] = sys.version_info) -> bool:
    major = version_info[0]
    minor = version_info[1]
    return major == REQUIRED_PYTHON_MAJOR and minor == REQUIRED_PYTHON_MINOR


def python_target_status(version_info: Sequence[int] = sys.version_info) -> str:
    return "supported" if is_supported_python(version_info) else "unsupported"


def is_virtual_environment() -> bool:
    return sys.prefix != sys.base_prefix


def tls_trust_store_status() -> str:
    try:
        stats = ssl.create_default_context(cafile=client_ca_file()).cert_store_stats()
        certificate_count = stats["x509_ca"]
    except KeyError, OSError, ValueError, ssl.SSLError:
        return "unavailable"
    return "available" if certificate_count > 0 else "unavailable"
