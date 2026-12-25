# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json

from pydantic import SecretStr

from arrna import Blocked, Desired
from arrna.effects import (
    CommandProbe,
    PodPart,
    ReadyCheck,
    RunService,
    Watch,
    WriteFile,
)
from genes.gluetun.facts import GluetunSettings, VpnConfig
from genes.vpn_gateway.facts import ApiServer, GatewayNetwork, PublicNetworkError, split_cidrs

CONTAINER = "gluetun"
EXPORTER = "gluetun-exporter"
EXPORTER_PORT = 8001
RULES = "/iptables/post-rules.txt"
NEEDS_ADDRESSES = frozenset({"mullvad", "custom"})
KEY = "private-key"


def config(settings: GluetunSettings) -> VpnConfig | Blocked:
    """Today's checks and messages. With `custom-overrides`, only cluster-cidrs is checked."""
    try:
        overrides = _overrides(settings.custom_overrides)
    except ValueError as e:
        return Blocked(reason=f"custom-overrides: {e}")
    cidrs = settings.cluster_cidrs.strip()
    provider = settings.vpn_provider.strip().lower()
    secret = settings.wireguard_private_key_secret
    key = secret.content.get(KEY) if secret else None
    try:
        cidrs = ",".join(str(n) for n in split_cidrs(cidrs))
    except PublicNetworkError as e:
        return Blocked(reason=f"cluster-cidrs must only list private networks: {e.network}")
    except ValueError:
        # The value reaches shell scripts in privileged containers.
        return Blocked(reason="cluster-cidrs must be a comma-separated list of CIDRs")
    if overrides:
        if not cidrs:
            return Blocked(reason="cluster-cidrs config is required")
    elif error := _invalid(settings, cidrs, provider, key is not None):
        return Blocked(reason=error)
    environment: dict[str, str | SecretStr] = {
        "VPN_SERVICE_PROVIDER": provider,
        "VPN_BLOCK_OTHER_TRAFFIC": "true",
        "DOT": "on" if settings.dns_over_tls else "off",
    }
    if key is not None:
        environment |= {"VPN_TYPE": "wireguard", "WIREGUARD_PRIVATE_KEY": key}
        if addresses := settings.wireguard_addresses.strip():
            environment["WIREGUARD_ADDRESSES"] = addresses
        if provider == "custom":
            environment |= {
                "VPN_ENDPOINT_IP": settings.vpn_endpoint_ip.strip(),
                "VPN_ENDPOINT_PORT": str(settings.vpn_endpoint_port),
                "WIREGUARD_PUBLIC_KEY": settings.wireguard_public_key.strip(),
            }
    if countries := settings.server_countries.strip():
        environment["SERVER_COUNTRIES"] = countries
    if cities := settings.server_cities.strip():
        environment["SERVER_CITIES"] = cities
    return VpnConfig(cluster_cidrs=cidrs, environment=environment, overrides=overrides)


def _overrides(raw: str) -> dict[str, str]:
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("custom-overrides must be a JSON object")
    return {str(k): str(v) for k, v in parsed.items()}


def _invalid(settings: GluetunSettings, cidrs: str, provider: str, has_key: bool) -> str | None:
    if settings.vpn_type.strip().lower() != "wireguard":
        return "OpenVPN is not supported"
    if not cidrs:
        return "cluster-cidrs config is required"
    if not provider:
        return "vpn-provider config is required"
    if settings.wireguard_private_key_secret is None:
        return "wireguard-private-key-secret is required"
    if provider in NEEDS_ADDRESSES and not settings.wireguard_addresses.strip():
        return f"wireguard-addresses is required for provider '{provider}'"
    if provider == "custom" and not settings.vpn_endpoint_ip.strip():
        return "vpn-endpoint-ip is required for custom provider"
    if provider == "custom" and not settings.wireguard_public_key.strip():
        return "wireguard-public-key is required for custom provider"
    if not has_key:
        return "Secret not found or missing private-key"
    return None


def _direct(config: VpnConfig, api: ApiServer) -> list[str]:
    """What stays off the tunnel: the cluster, and the API server's own address.

    On Cilium, calls to the API service reach the API server's own address. Sent into a dead
    tunnel, a pod's charm could no longer reach Kubernetes to fix its own routes.
    """
    cidrs = [c.strip() for c in config.cluster_cidrs.split(",") if c.strip()]
    servers = [f"{address}/{32 if ':' not in address else 128}" for address in api.addresses]
    return list(dict.fromkeys(cidrs + servers))


def network(config: VpnConfig, api: ApiServer) -> GatewayNetwork:
    return GatewayNetwork(cluster_cidrs=",".join(_direct(config, api)))


def workload(config: VpnConfig, api: ApiServer) -> Desired:
    cidrs = [c.strip() for c in config.cluster_cidrs.split(",") if c.strip()]
    # Gluetun's firewall lets out only the tunnel and these.
    outbound = _direct(config, api)
    # Kubelet probes and the clients' VXLAN traffic come in from the cluster.
    rules = "\n".join(f"iptables -I INPUT -s {cidr} -j ACCEPT" for cidr in cidrs)
    environment = {
        **config.environment,
        "FIREWALL_OUTBOUND_SUBNETS": ",".join(outbound),
        **config.overrides,
    }
    return Desired.of(
        # pod-gateway's routing needs it. Only a new pod has it.
        PodPart(
            kind="container-field",
            target=CONTAINER,
            name="securityContext",
            value={"privileged": True},
        ),
        WriteFile(container=CONTAINER, path=RULES, content=rules, uid=0, gid=0),
        RunService(
            container=CONTAINER,
            name=CONTAINER,
            command="/gluetun-entrypoint",
            environment=environment,
            # Gluetun reads the rules only when it starts.
            restart_on=(rules,),
        ),
        # A dead or revived tunnel wakes the charm within seconds, not at the next hook.
        Watch(
            container=CONTAINER,
            name="tunnel",
            probe=CommandProbe(command=("nc", "-z", "-w", "2", "1.1.1.1", "443")),
        ),
    )


def exporter(config: VpnConfig) -> Desired:
    return Desired.of(
        RunService(
            container=EXPORTER,
            name=EXPORTER,
            command="/opt/gluetun-exporter",
            environment={
                "GLUETUN_URL": "http://localhost:8000",
                "EXPORTER_PORT": str(EXPORTER_PORT),
                "EXPORTER_INTERVAL": "30",
            },
        ),
    )


def readiness() -> Desired:
    """Kubernetes sends clients only to the unit whose gluetun knows its public IP."""
    url = "http://localhost:8000/v1/publicip/ip"
    return Desired.of(ReadyCheck(container=CONTAINER, name=f"{CONTAINER}-ready", url=url))
