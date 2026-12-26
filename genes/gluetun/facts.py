# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping

from pydantic import SecretStr

from arrna import ConfigSecret, Fact, Settings


class GluetunSettings(Settings):
    cluster_cidrs: str = ""
    vpn_provider: str = ""
    vpn_type: str = "wireguard"
    wireguard_private_key_secret: ConfigSecret | None = None
    wireguard_addresses: str = ""
    server_countries: str = ""
    server_cities: str = ""
    vpn_endpoint_ip: str = ""
    vpn_endpoint_port: int = 51820
    wireguard_public_key: str = ""
    dns_over_tls: bool = False
    custom_overrides: str = ""


class VpnConfig(Fact):
    """A configuration gluetun can run with."""

    cluster_cidrs: str
    environment: Mapping[str, str | SecretStr]
    overrides: Mapping[str, str]
    """Set by the user in `custom-overrides`. They win over everything the charm sets."""
