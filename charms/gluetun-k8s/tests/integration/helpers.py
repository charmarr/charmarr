# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Commands into the cluster for gluetun's tests, and how to build what they deploy."""

import functools
import json
import os
import subprocess
import sys
from ipaddress import ip_network
from pathlib import Path

import jubilant
import yaml

CHARM_DIR = Path(__file__).resolve().parents[2]
ROOT = CHARM_DIR.parents[1]
SERVER = Path(__file__).with_name("wg-server.yaml")
GLUETUN = "gluetun"
PROBE = "probe"
PROBE_IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
TUNNEL_END = "100.64.0.1"
INTERNET = "nc -z -w5 1.1.1.1 443"
CLUSTER_NAME = "kubernetes.default.svc.cluster.local"


# Ubuntu 26.04's AppArmor confines /usr/bin/nslookup in containers too, and it crashes on exit.
# A copy elsewhere is not confined.
NSLOOKUP = "cp -f /usr/bin/nslookup /tmp/nslookup && /tmp/nslookup"


def resolves(name: str) -> str:
    return f"{NSLOOKUP} {name} | grep -q '^Name:'"


def answered(name: str) -> str:
    """Succeeds on any answer, also on "no such name". Only silence fails."""
    return f"{NSLOOKUP} -timeout=3 -retry=1 {name}"


def settle(juju: jubilant.Juju, restarting: bool = False) -> None:
    """Both apps active and quiet. On failure, what the agents logged, as CI keeps nothing else."""
    try:
        juju.wait(
            lambda s: jubilant.all_active(s) and jubilant.all_agents_idle(s),
            error=None if restarting else jubilant.any_error,
            timeout=900,
            delay=3,
            successes=3,
        )
    except jubilant.WaitError:
        print(juju.cli("debug-log", "--replay", "--no-tail", "--level", "WARNING"), flush=True)
        raise


def status(s: jubilant.Status, app: str) -> str:
    return s.apps[app].app_status.message


def ensure_model(juju: jubilant.Juju) -> None:
    """pytest-jubilant hides add-model's errors, so the model may be missing. Make it, or fail."""
    try:
        juju.cli("show-model", juju.model or "", include_model=False)
    except jubilant.CLIError:
        print(f"Model {juju.model} is missing, making it again", flush=True)
        juju.add_model(juju.model or "")


def start_server(juju: jubilant.Juju) -> None:
    """The WireGuard server, or what stopped it, as CI keeps nothing else."""
    applied = kubectl(juju, "apply", "-f", str(SERVER))
    assert applied.returncode == 0, applied.stderr
    ready = kubectl(juju, "wait", "--for=condition=ready", "pod/wg-server", "--timeout=300s")
    if ready.returncode == 0:
        return
    found = [
        kubectl(juju, "describe", "pod", "wg-server").stdout,
        kubectl(juju, "logs", "wg-server", "--tail=30").stdout,
        kubectl(juju, "logs", "wg-server", "--previous", "--tail=30").stdout,
        subprocess.run(["modinfo", "wireguard"], capture_output=True, text=True).stderr,
        subprocess.run(["uname", "-r"], capture_output=True, text=True).stdout,
    ]
    raise AssertionError("The WireGuard server did not start\n" + "\n".join(found))


def kubectl(juju: jubilant.Juju, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "-n", juju.model or "", *args], capture_output=True, text=True, timeout=330
    )


def kube(juju: jubilant.Juju, *args: str) -> dict:
    return json.loads(kubectl(juju, *args, "-o", "json").stdout)


def in_server(juju: jubilant.Juju, command: str) -> str:
    done = kubectl(juju, "exec", "wg-server", "--", "sh", "-c", command)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def in_probe(juju: jubilant.Juju, command: str, container: str = PROBE) -> bool:
    """Whether a command succeeds in the probe. kubectl reaches containers Juju does not know."""
    done = kubectl(juju, "exec", f"{PROBE}-0", "-c", container, "--", "sh", "-c", command)
    return done.returncode == 0


def client_settings(juju: jubilant.Juju) -> dict[str, str]:
    configmap = kube(juju, "get", "configmap", f"{PROBE}-gateway-client-config")
    lines = configmap["data"]["settings.sh"].splitlines()
    return {k: v.strip('"') for k, v in (line.split("=", 1) for line in lines if "=" in line)}


def cluster_cidrs() -> str:
    """The pod and service networks this cluster uses. Not the API server: the charm adds it.

    Clusters differ: ck8s gives pods 10.1.0.0/16, the CI runners 10.100.0.0/16.
    """
    nodes = kube_all("get", "nodes")["items"]
    node_ips = {a["address"] for n in nodes for a in n["status"].get("addresses", [])}
    pods = kube_all("get", "pods", "-A")["items"]
    pod_ips = {p["status"]["podIP"] for p in pods if p["status"].get("podIP")} - node_ips
    service = kube_all("-n", "default", "get", "service", "kubernetes")["spec"]["clusterIP"]
    networks = {str(ip_network(f"{ip}/16", strict=False)) for ip in pod_ips}
    networks.add(str(ip_network(f"{service}/24", strict=False)))
    return ",".join(sorted(networks))


def api_server() -> str:
    """The API server's own address and port, where Cilium really sends the API service."""
    slice_ = kube_all(
        "-n", "default", "get", "endpointslice", "-l", "kubernetes.io/service-name=kubernetes"
    )["items"][0]
    return f"{slice_['endpoints'][0]['addresses'][0]} {slice_['ports'][0]['port']}"


def kube_all(*args: str) -> dict:
    out = subprocess.run(
        ["kubectl", *args, "-o", "json"], check=True, capture_output=True, text=True, timeout=60
    )
    return json.loads(out.stdout)


def packed(charm: Path) -> Path:
    """The charm CI built, or packed here with the shared code it imports."""
    if built := os.environ.get("CHARM_PATH"):
        return Path(built)
    return build(charm)


def probe() -> Path:
    if built := os.environ.get("TEST_CHARMS_DIR"):
        return next(Path(built).glob("arrna-vpn-probe_*.charm"))
    return build(ROOT / "tests/charms/vpn-probe")


@functools.cache
def build(charm: Path) -> Path:
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools/build.py"), str(charm)],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(done.stdout.split()[-1])


def resources(charm: Path) -> dict[str, str]:
    meta = yaml.safe_load((charm / "charmcraft.yaml").read_text())
    return {name: r["upstream-source"] for name, r in meta["resources"].items()}
