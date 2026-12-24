# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Commands into the model for SABnzbd's tests, and how to build what they deploy."""

import functools
import json
import os
import shlex
import subprocess
import sys
from ipaddress import ip_network
from pathlib import Path
from typing import Any

import jubilant
import yaml

CHARM_DIR = Path(__file__).resolve().parents[2]
ROOT = CHARM_DIR.parents[1]
SABNZBD = "sabnzbd"
STORAGE = "charmarr-storage"
RADARR = "radarr"
GLUETUN = "gluetun"
GLUETUN_DIR = ROOT / "charms/gluetun-k8s"
WG_SERVER = GLUETUN_DIR / "tests/integration/wg-server.yaml"
API = "http://localhost:8080/api"


def settle(juju: jubilant.Juju) -> None:
    """All apps active and quiet. On failure, what the agents logged, as CI keeps nothing else."""
    try:
        juju.wait(
            lambda s: jubilant.all_active(s) and jubilant.all_agents_idle(s),
            error=jubilant.any_error,
            timeout=900,
            delay=3,
            successes=3,
        )
    except jubilant.WaitError:
        print(juju.cli("debug-log", "--replay", "--no-tail", "--level", "WARNING"), flush=True)
        raise


def ensure_model(juju: jubilant.Juju) -> None:
    """pytest-jubilant hides add-model's errors, so the model may be missing. Make it, or fail."""
    try:
        juju.cli("show-model", juju.model or "", include_model=False)
    except jubilant.CLIError:
        print(f"Model {juju.model} is missing, making it again", flush=True)
        juju.add_model(juju.model or "")


def deploy_storage(juju: jubilant.Juju) -> None:
    juju.deploy(
        "charmarr-storage-k8s",
        app=STORAGE,
        channel=os.environ.get("CHARMARR_STORAGE_CHANNEL", "latest/edge"),
        trust=True,
        config={
            "backend-type": "storage-class",
            "storage-class": "csi-rawfile-default",
            # csi-rawfile-default is ReadWriteOnce only. The charm defaults to ReadWriteMany.
            "access-mode": "ReadWriteOnce",
            "size": "1Gi",
            "puid": "1000",
            "pgid": "1000",
        },
    )


def api_key(juju: jubilant.Juju) -> str:
    secrets = json.loads(juju.cli("list-secrets", "--format=json"))
    found = [
        s for s, i in secrets.items() if i.get("owner") == SABNZBD and i.get("label") == "api-key"
    ]
    assert found, f"{SABNZBD} owns no api-key secret: {secrets}"
    shown = json.loads(juju.cli("show-secret", found[0], "--reveal", "--format=json"))
    return shown[found[0]]["content"]["Data"]["api-key"]


def get(juju: jubilant.Juju, mode: str) -> tuple[int, Any]:
    """The status code and JSON body of an API call, made from inside SABnzbd's pod."""
    url = f"{API}?mode={mode}&output=json&apikey={api_key(juju)}"
    # juju exec runs it in a shell, where the URL's `&` would end the command.
    done = juju.exec(
        "curl", "-s", "--max-time", "10", "-w", r"\n%{http_code}", shlex.quote(url),
        unit=f"{SABNZBD}/0",
    )  # fmt: skip
    body, code = done.stdout.rsplit("\n", 1)
    return int(code), json.loads(body) if body else None


def relation_data(juju: jubilant.Juju, unit: str, endpoint: str, key: str) -> dict[str, Any]:
    """What the other side of a relation published, as the unit sees it."""
    shown = json.loads(juju.cli("show-unit", unit, "--format=json"))
    for relation in shown[unit].get("relation-info", []):
        if relation.get("endpoint") == endpoint and key in relation.get("application-data", {}):
            return json.loads(relation["application-data"][key])
    raise AssertionError(f"{unit} sees no {key} on {endpoint}")


def kubectl(juju: jubilant.Juju, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "-n", juju.model or "", *args], capture_output=True, text=True, timeout=330
    )


def kube(juju: jubilant.Juju, *args: str) -> dict:
    return json.loads(kubectl(juju, *args, "-o", "json").stdout)


def start_server(juju: jubilant.Juju) -> None:
    applied = kubectl(juju, "apply", "-f", str(WG_SERVER))
    assert applied.returncode == 0, applied.stderr
    ready = kubectl(juju, "wait", "--for=condition=ready", "pod/wg-server", "--timeout=300s")
    assert ready.returncode == 0, kubectl(juju, "logs", "wg-server", "--tail=30").stdout


def in_server(juju: jubilant.Juju, command: str) -> str:
    done = kubectl(juju, "exec", "wg-server", "--", "sh", "-c", command)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def cluster_cidrs() -> str:
    """The pod and service networks this cluster uses. Not the API server: the charm adds it.

    Clusters differ: ck8s gives pods 10.1.0.0/16, the CI runners 10.100.0.0/16.
    """

    def kube(*args: str) -> dict[str, Any]:
        done = subprocess.run(
            ["kubectl", *args, "-o", "json"],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return json.loads(done.stdout)

    nodes = kube("get", "nodes")["items"]
    node_ips = {a["address"] for n in nodes for a in n["status"].get("addresses", [])}
    pods = kube("get", "pods", "-A")["items"]
    pod_ips = {p["status"]["podIP"] for p in pods if p["status"].get("podIP")} - node_ips
    service = kube("-n", "default", "get", "service", "kubernetes")["spec"]["clusterIP"]
    networks = {str(ip_network(f"{ip}/16", strict=False)) for ip in pod_ips}
    networks.add(str(ip_network(f"{service}/24", strict=False)))
    return ",".join(sorted(networks))


def deploy_gluetun(juju: jubilant.Juju) -> None:
    start_server(juju)
    key = juju.add_secret("vpn-key", {"private-key": in_server(juju, "cat /keys/client")})
    juju.deploy(
        str(other_charm(GLUETUN_DIR.name)),
        app=GLUETUN,
        trust=True,
        resources=resources(GLUETUN_DIR),
        config={
            "vpn-provider": "custom",
            "vpn-endpoint-ip": kube(juju, "get", "pod", "wg-server")["status"]["podIP"],
            "wireguard-public-key": in_server(juju, "/tmp/wg pubkey < /keys/server"),
            "wireguard-addresses": "100.64.0.2/32",
            "wireguard-private-key-secret": str(key),
            "cluster-cidrs": cluster_cidrs(),
        },
    )
    juju.cli("grant-secret", "vpn-key", GLUETUN)


def packed(charm: Path) -> Path:
    """The charm CI built, or packed here with the shared code it imports."""
    if built := os.environ.get("CHARM_PATH"):
        return Path(built)
    return build(charm)


def other_charm(name: str) -> Path:
    """Another charm of this repository, as CI packed it for the suites, or packed here."""
    if built := os.environ.get("TEST_CHARMS_DIR"):
        return next(Path(built).glob(f"{name}_*.charm"))
    return build(ROOT / "charms" / name)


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
