"""Native TLS composition for the closed managed Core surface."""

from __future__ import annotations

import ipaddress
import ssl
from pathlib import Path
from typing import Any


class ManagedTransportUnavailable(RuntimeError):
    """Sanitized transport startup failure; never includes private key material."""


def build_managed_https_server(
    *,
    app: Any,
    host: str,
    port: int,
    certificate_file: Path,
    private_key_file: Path,
):
    """Construct a native-TLS server without trusting proxy identity headers.

    The application supplies the closed managed routes and exact public origin.
    This function neither enrolls a node nor grants a namespace ownership lease.
    The caller retains the namespace lifecycle while the server is running.
    """
    try:
        ipaddress.ip_address(host)
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate_file, private_key_file)
        import uvicorn

        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            ssl_context_factory=lambda _config, _default: context,
            proxy_headers=False,
            access_log=False,
            server_header=False,
            log_config=None,
            lifespan="on",
        )
        return uvicorn.Server(config)
    except ImportError, OSError, ValueError:
        raise ManagedTransportUnavailable("Managed HTTPS transport is unavailable.") from None


def run_managed_https_server(**configuration) -> None:
    """Run the configured managed service with native TLS."""
    server = build_managed_https_server(**configuration)
    server.run()
    if not server.started:
        raise ManagedTransportUnavailable("Managed HTTPS transport did not start.")
