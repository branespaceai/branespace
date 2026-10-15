"""Explicit TLS defaults for a prepared personal Python runtime.

This is process composition, not a new trust authority or a Python startup hook.
The distribution's existing inventory identifies prepared runtimes. Ordinary
interpreters retain their own defaults; explicit SSLContext CA arguments win.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

CA_BUNDLE = "branespace-ca.pem"
CA_DIRECTORY = "branespace-ca.d"


def bundled_tls_environment(*, validate: bool = True) -> dict[str, str]:
    runtime = Path(sys.base_prefix)
    marker = runtime / "desktop-runtime.json"
    bundle = runtime / CA_BUNDLE
    directory = runtime / CA_DIRECTORY
    app = runtime.parent / "desktop.json"
    if not any(path.exists() or path.is_symlink() for path in (marker, bundle, directory, app)):
        return {}
    environment = {"SSL_CERT_FILE": str(bundle), "SSL_CERT_DIR": str(directory)}
    if not validate:
        return environment
    try:
        for path in (marker, bundle):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
                raise ValueError("prepared runtime TLS trust is unavailable")
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or any(directory.iterdir()):
            raise ValueError("prepared runtime TLS trust is unavailable")
    except OSError:
        raise ValueError("prepared runtime TLS trust is unavailable") from None
    # Set both paths: OpenSSL must not supplement the bundle with certificates
    # from its compile-time host-Python directory. No ambient values are copied.
    return environment


def configure_bundled_tls() -> None:
    # Keep status/removal commands available even when trust is damaged. Setting
    # the missing paths still prevents OpenSSL's host-Python fallback; process
    # launch validates them inside the supervisor's bounded failure handling.
    environment = bundled_tls_environment(validate=False)
    if environment:
        os.environ.update(environment)
        os.environ.pop("SSLKEYLOGFILE", None)


def client_ca_file(explicit: str | None = None) -> str | None:
    """Select prepared client roots without Windows' supplemental system store.

    Passing a CA file to SSLContext is necessary: Windows load_default_certs()
    adds its OS stores even when SSL_CERT_FILE names the prepared bundle.
    An explicitly configured connection keeps its own trust selection.
    """
    if explicit is not None:
        return explicit
    return bundled_tls_environment().get("SSL_CERT_FILE")
