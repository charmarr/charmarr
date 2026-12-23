# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Helper functions specific to gluetun-k8s integration tests."""

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import jubilant
from pydantic import BaseModel
from pytest_jubilant import pack
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_fixed

from charmarr_lib.testing import get_oci_resources

logger = logging.getLogger(__name__)

CHARM_DIR = Path(__file__).parent.parent.parent
ROOT = CHARM_DIR.parent.parent
KUBECTL_TIMEOUT = 60
PROBE = "probe"
PROBE_POD = f"{PROBE}-0"
PROBE_IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
PROBE_SIDECAR = "vpn-route-sidecar"
PROBE_CONFIGMAP = f"{PROBE}-gateway-client-config"
TRACE_URL = "http://1.1.1.1/cdn-cgi/trace"
INTERNET = "1.1.1.1 443"
EXTERNAL_IP_ATTEMPTS = 3
EXTERNAL_IP_WAIT = 5


class ProbeError(RuntimeError):
    """A command could not run in the probe."""


class VXLANInfo(BaseModel):
    """The probe's tunnel interface to the gateway."""

    exists: bool
    ip: str


class PodContainers(BaseModel):
    """The containers in a StatefulSet's pod template."""

    containers: list[str]
    init_containers: list[str]


def kubectl(juju: jubilant.Juju, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "-n", juju.model or "", *args],
        capture_output=True,
        text=True,
        timeout=KUBECTL_TIMEOUT,
    )


def kube_json(juju: jubilant.Juju, *args: str) -> dict[str, Any] | None:
    """An object as JSON, or None if it does not exist."""
    result = kubectl(juju, "get", *args, "-o", "json")
    return json.loads(result.stdout) if result.returncode == 0 else None


def run_in_probe(
    juju: jubilant.Juju, command: str, container: str = PROBE
) -> subprocess.CompletedProcess[str]:
    """Run a shell command in the probe's pod. kubectl reaches the containers Juju does not know."""
    return kubectl(juju, "exec", PROBE_POD, "-c", container, "--", "sh", "-c", command)


def pack_probe_charm() -> Path:
    """The probe CI packed, or packed here with the shared code it imports."""
    if built := os.environ.get("TEST_CHARMS_DIR"):
        return next(Path(built).glob("arrna-vpn-probe_*.charm"))
    packed = subprocess.run(
        [sys.executable, str(ROOT / "tools/build.py"), str(ROOT / "tests/charms/vpn-probe")],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(packed.stdout.split()[-1])


def deploy_probe(juju: jubilant.Juju) -> None:
    """Deploy the probe: a pod behind the kill switch whose workload only waits."""
    if PROBE in juju.status().apps:
        return
    juju.deploy(
        str(pack_probe_charm()),
        app=PROBE,
        trust=True,
        resources={"probe-image": PROBE_IMAGE},
    )


def pack_gluetun_charm() -> Path:
    """Pack the gluetun charm and return path to .charm file."""
    logger.info("Packing charm from %s", CHARM_DIR)
    return pack(CHARM_DIR)


def deploy_gluetun_charm(
    juju: jubilant.Juju,
    charm_path: Path,
    config: dict[str, str],
    secret_uri: str,
) -> None:
    """Deploy gluetun charm with VPN configuration."""
    full_config = {**config, "wireguard-private-key-secret": secret_uri}
    logger.info(
        "Deploying gluetun with config: %s",
        {k: v for k, v in full_config.items() if "key" not in k.lower()},
    )
    juju.deploy(
        str(charm_path),
        app="gluetun",
        trust=True,
        config={k: str(v) for k, v in full_config.items()},
        resources=get_oci_resources(CHARM_DIR),
    )


@retry(
    retry=retry_if_exception_type(ProbeError),
    stop=stop_after_attempt(EXTERNAL_IP_ATTEMPTS),
    wait=wait_fixed(EXTERNAL_IP_WAIT),
    reraise=True,
)
def get_external_ip(juju: jubilant.Juju) -> str:
    """The address the probe's traffic leaves the internet from, as Cloudflare sees it.

    A third-party service over the tunnel can drop a connection that says nothing about
    the VPN. Retry before believing it.
    """
    result = run_in_probe(juju, f"wget -qO- -T5 {TRACE_URL}")
    for line in result.stdout.splitlines():
        if line.startswith("ip="):
            return line.removeprefix("ip=")
    raise ProbeError(f"No answer from {TRACE_URL}: {result.stderr.strip()}")


def get_vxlan_info(juju: jubilant.Juju) -> VXLANInfo:
    """The probe's vxlan0 interface and its IPv4 address."""
    result = run_in_probe(juju, "ip -4 -o addr show dev vxlan0")
    fields = result.stdout.split()
    ip = fields[fields.index("inet") + 1] if "inet" in fields else ""
    return VXLANInfo(exists=result.returncode == 0, ip=ip)


def get_gateway_client_settings(juju: jubilant.Juju) -> dict[str, str]:
    """The variables in the probe's settings.sh, which pod-gateway reads on start."""
    configmap = kube_json(juju, "configmap", PROBE_CONFIGMAP)
    assert configmap is not None, f"ConfigMap {PROBE_CONFIGMAP} not found"
    lines = configmap["data"]["settings.sh"].splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line)
    return {name: value.strip('"') for name, value in pairs}


def configmap_exists(juju: jubilant.Juju, name: str) -> bool:
    return kube_json(juju, "configmap", name) is not None


def get_pod_containers(juju: jubilant.Juju, app: str) -> PodContainers:
    statefulset = kube_json(juju, "statefulset", app)
    assert statefulset is not None, f"StatefulSet {app} not found"
    spec = statefulset["spec"]["template"]["spec"]
    return PodContainers(
        containers=[c["name"] for c in spec["containers"]],
        init_containers=[c["name"] for c in spec.get("initContainers") or []],
    )


def can_reach_internet(juju: jubilant.Juju) -> bool:
    return run_in_probe(juju, f"nc -z -w5 {INTERNET}").returncode == 0


def has_kill_switch(juju: jubilant.Juju) -> bool:
    """The firewall chain the kill switch adds to the pod's network namespace."""
    rules = run_in_probe(juju, "iptables -S CHARMARR-KILL-SWITCH", container=PROBE_SIDECAR)
    return rules.returncode == 0


def get_app_status(juju: jubilant.Juju, app: str) -> tuple[str, str]:
    status = juju.status().apps.get(app)
    if not status:
        return ("unknown", "App not found")
    return (status.app_status.current, status.app_status.message)


def get_gluetun_status(juju: jubilant.Juju) -> tuple[str, str]:
    """Get gluetun charm status and message."""
    status = juju.status()
    app = status.apps.get("gluetun")
    if not app:
        return ("unknown", "App not found")
    return (app.app_status.current, app.app_status.message)


def extract_vpn_ip_from_status(message: str) -> str | None:
    """Extract VPN IP from status message like 'VPN connected (1.2.3.4)'."""
    match = re.search(r"\(([0-9.]+)\)", message)
    return match.group(1) if match else None
