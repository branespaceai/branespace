"""Explicit local TCP and bounded public certificate trust; never credentials."""

import base64
import re
import ssl
from pathlib import Path

from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField


def setup_fields(*, personal=False, certificate=True):
    choices = (("tls", "TLS · verify server identity"),)
    if personal:
        choices += (("local-tcp", "Local TCP · this computer only"),)
    fields = (
        StorageSetupField(
            "transport",
            "Connection security",
            "choice",
            "tls",
            choices=choices,
            section="security",
            help=(
                "TLS verifies the server using the database driver's trust store. Local TCP is "
                "unencrypted and restricted to this computer; it is never selected automatically."
            ),
        ),
    )
    if certificate:
        fields += (
            StorageSetupField(
                "tls_ca_certificate",
                "Custom CA certificate (optional)",
                "certificate",
                "",
                limit=24576,
                optional=True,
                section="security",
                when=("transport", "tls"),
                help=(
                    "Usually unnecessary. If your database uses a private CA, select its public PEM "
                    "certificate supplied by your administrator. Never select a private key. "
                    "The checksum is calculated automatically."
                ),
            ),
        )
    return fields


def certificate_bytes(value):
    if type(value) is not str or len(value) > 24576:
        raise ValueError("Invalid public CA certificate.")
    if not value:
        return b""
    content = base64.b64decode(value, validate=True)
    if base64.b64encode(content).decode("ascii") != value:
        raise ValueError("Noncanonical CA encoding.")
    # Accept only public certificate blocks, never private keys or mixed PEM files.
    pem = content.decode("ascii")
    blocks = re.findall(
        r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----", pem
    )
    if (
        not blocks
        or re.sub(
            r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----", "", pem
        ).strip()
    ):
        raise ValueError("Select a public PEM CA certificate.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cadata=pem)
    except ssl.SSLError:
        raise ValueError("Invalid public CA certificate.") from None
    return content


def validate_transport(host, transport, certificate="", path="", digest=""):
    if transport not in {"tls", "local-tcp"}:
        raise ValueError("Unknown database transport.")
    if transport == "local-tcp" and (
        host not in {"localhost", "127.0.0.1", "::1"} or certificate or path or digest
    ):
        raise ValueError("Local TCP requires an explicit loopback destination without TLS inputs.")
    content = certificate_bytes(certificate)
    if bool(path) != bool(digest) or (content and path):
        raise ValueError("Conflicting database trust inputs.")
    if path:
        target = Path(path)
        if (
            not target.is_absolute()
            or ".." in target.parts
            or len(path) > 1024
            or re.fullmatch(r"[a-f0-9]{64}", digest) is None
        ):
            raise ValueError("Invalid pinned CA file.")
    return content


def native_host(host, transport):
    # Do not resolve localhost through DNS or allow aliases for unencrypted access.
    return "127.0.0.1" if transport == "local-tcp" and host == "localhost" else host
