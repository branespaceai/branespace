"""Public-IP classification shared by the two distinct host network policies.

Syntax, DNS, TLS, deadlines and effect authority remain with each caller.
"""

from __future__ import annotations

import ipaddress

from branespace.kernel.domain.substrate.json_values import freeze_json_like

_BLOCKED = tuple(
    ipaddress.ip_network(value)
    for value in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "168.63.129.16/32",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20",
    )
)
_V6_GLOBAL = ipaddress.ip_network("2000::/3")

# Data describing the fixed classifier for exact policy commitments. This is
# not a configurable allowlist, destination proof, or permission to send bytes.
PUBLIC_ADDRESS_RULES = freeze_json_like(
    {
        "classifier": "python_ipaddress_global_nonreserved",
        "reject_flags": [
            "is_reserved",
            "is_multicast",
            "is_unspecified",
            "is_loopback",
            "is_link_local",
        ],
        "reject_scoped_ipv6": True,
        "allowed_ipv6_network": str(_V6_GLOBAL),
        "denied_networks": [str(network) for network in _BLOCKED],
    }
)


def require_public_address(value):
    if type(value) is not str or "%" in value:
        raise ValueError("public_network_address_unavailable")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("public_network_address_unavailable") from None
    if (
        not address.is_global
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or any(address.version == net.version and address in net for net in _BLOCKED)
        or (address.version == 6 and address not in _V6_GLOBAL)
    ):
        raise ValueError("public_network_address_unavailable")
    return str(address)
