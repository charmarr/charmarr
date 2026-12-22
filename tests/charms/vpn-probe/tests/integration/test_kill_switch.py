# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What the VPN kill switch lets out of a pod, checked from inside it.

Gluetun runs with made-up WireGuard keys, against a server at a documentation address that
never answers: the gateway and its tunnel work, the VPN never connects. A real provider
must not be used: ProtonVPN accepted a random key. Traffic that does go through the tunnel leaving with the VPN's address is
checked in the full stack test, which has a real key.

The tests run in order and share one deployment. Later ones break the pod on purpose.
"""

import base64
import json
import os
import secrets
import subprocess
import sys
from collections.abc import Callable
from ipaddress import ip_network
from pathlib import Path

import jubilant
import pytest

ROOT = Path(__file__).resolve().parents[5]
PROBE = "probe"
POD = f"{PROBE}-0"
GLUETUN = "gluetun"
GLUETUN_CHANNEL = os.environ.get("CHARMARR_GLUETUN_CHANNEL", "latest/edge")
TUNNEL_GATEWAY = "172.16.0.1"
INTERNET = ("1.1.1.1", 443)
# Ubuntu 26.04's AppArmor makes /usr/bin/dig crash on exit, also in containers, so a check
# with it would pass or fail whatever the network did. A copy elsewhere is not confined.
DIG = "cp /usr/bin/dig /tmp/dig && /tmp/dig"
INTERNET_V6 = ("2606:4700:4700::1111", 443)


def connects(host: str, port: int) -> str:
    """A Python one-liner, as the charm container has no nc."""
    return f"python3 -c \"import socket; socket.create_connection(('{host}', {port}), timeout=3)\""


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    probe = os.environ.get("CHARM_PATH") or _pack()
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    secret = juju.add_secret("vpn-key", {"private-key": key})
    juju.deploy(
        "gluetun-k8s",
        app=GLUETUN,
        channel=GLUETUN_CHANNEL,
        trust=True,
        config={
            "vpn-provider": "custom",
            "vpn-endpoint-ip": "192.0.2.1",
            "wireguard-public-key": base64.b64encode(secrets.token_bytes(32)).decode(),
            "wireguard-addresses": "10.64.0.2/32",
            # Gluetun's own firewall needs the API server too. On Cilium it is outside the
            # pod and service CIDRs. Gluetun's port will find it by itself.
            "cluster-cidrs": cluster_cidrs(),
            "wireguard-private-key-secret": str(secret),
        },
    )
    juju.cli("grant-secret", "vpn-key", GLUETUN)
    juju.deploy(
        probe,
        app=PROBE,
        trust=True,
        resources={"probe-image": "ghcr.io/angelnu/pod-gateway:v1.13.0"},
    )
    juju.integrate(f"{PROBE}:vpn-gateway", f"{GLUETUN}:vpn-gateway")
    try:
        juju.wait(_guarded, error=_crashed, timeout=900)
    except Exception:
        _explain(juju)
        raise
    return juju


def _crashed(status: jubilant.Status) -> bool:
    units = {**status.get_units(GLUETUN), **status.get_units(PROBE)}
    return any(unit.workload_status.current == "error" for unit in units.values())


def _explain(juju: jubilant.Juju) -> None:
    """What a failed setup needs looked at, as CI keeps nothing else."""
    model = juju.model or ""
    commands = [
        ["get", "nodes", "-o", "wide"],
        ["get", "pods", "-A", "-o", "wide"],
        ["-n", "default", "get", "endpointslice", "-o", "yaml"],
        ["-n", model, "describe", "pod", f"{GLUETUN}-0"],
        ["-n", model, "describe", "pod", POD],
        *(
            ["-n", model, "logs", pod, "-c", container, *previous, "--tail=80"]
            for pod, containers in (
                (f"{GLUETUN}-0", ("gluetun", "charm", "gateway-sidecar")),
                (POD, ("vpn-route-init", "vpn-route-sidecar", "charm")),
            )
            for container in containers
            for previous in ([], ["--previous"])
        ),
        ["-n", model, "get", "configmap", f"{PROBE}-gateway-client-config", "-o", "yaml"],
    ]
    for args in commands:
        out = subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=60)
        print(f"$ kubectl {' '.join(args)}\n{out.stdout}{out.stderr}", flush=True)


def _pack() -> str:
    packed = subprocess.run(
        [sys.executable, str(ROOT / "tools/build.py"), str(ROOT / "tests/charms/vpn-probe")],
        check=True,
        capture_output=True,
        text=True,
    )
    return packed.stdout.split()[-1]


def _guarded(status: jubilant.Status) -> bool:
    """The probe waits for a VPN that never connects, behind its firewall."""
    unit = status.apps[PROBE].units.get(f"{PROBE}/0")
    return (
        unit is not None
        and unit.workload_status.message == "Waiting for VPN connection"
        and unit.juju_status.current == "idle"
    )


def run(juju: jubilant.Juju, container: str, command: str) -> subprocess.CompletedProcess[str]:
    """Run a command in one of the pod's containers. kubectl reaches the ones Juju does not know."""
    return subprocess.run(
        [
            "kubectl",
            "-n",
            juju.model or "",
            "exec",
            POD,
            "-c",
            container,
            "--",
            "sh",
            "-c",
            command,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )


def succeeds(juju: jubilant.Juju, container: str, command: str) -> bool:
    return run(juju, container, command).returncode == 0


def kube(juju: jubilant.Juju, *args: str) -> dict:
    out = subprocess.run(
        ["kubectl", "-n", juju.model or "", *args, "-o", "json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


def api_server() -> tuple[str, int]:
    found = subprocess.run(
        [
            "kubectl",
            "-n",
            "default",
            "get",
            "endpointslice",
            "-l",
            "kubernetes.io/service-name=kubernetes",
            "-o",
            "json",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    item = json.loads(found.stdout)["items"][0]
    return item["endpoints"][0]["addresses"][0], item["ports"][0]["port"]


def cluster_cidrs() -> str:
    """The pod and service networks this cluster uses, and the API server's address.

    Clusters differ: ck8s gives pods 10.1.0.0/16, the CI runners 10.100.0.0/16. A missing pod
    network makes gluetun's firewall drop the kubelet's health checks, and gluetun restarts
    forever. The service address is widened to Canonical Kubernetes' /24.
    """
    if declared := os.environ.get("CHARMARR_CLUSTER_CIDRS"):
        return declared
    nodes = kube_all("get", "nodes")["items"]
    node_ips = {a["address"] for n in nodes for a in n["status"].get("addresses", [])}
    pods = kube_all("get", "pods", "-A")["items"]
    pod_ips = {p["status"]["podIP"] for p in pods if p["status"].get("podIP")} - node_ips
    service = kube_all("-n", "default", "get", "service", "kubernetes")["spec"]["clusterIP"]
    networks = {str(ip_network(f"{ip}/16", strict=False)) for ip in pod_ips}
    networks.add(str(ip_network(f"{service}/24", strict=False)))
    networks.add(f"{api_server()[0]}/32")
    return ",".join(sorted(networks))


def kube_all(*args: str) -> dict:
    out = subprocess.run(
        ["kubectl", *args, "-o", "json"], check=True, capture_output=True, text=True, timeout=60
    )
    return json.loads(out.stdout)


BLOCKED: list[tuple[str, Callable[[], str]]] = [
    ("tcp", lambda: f"nc -z -w3 {INTERNET[0]} {INTERNET[1]}"),
    ("udp", lambda: f"{DIG} +tries=1 +time=3 @1.1.1.1 example.com"),
    ("icmp", lambda: "ping -c1 -W3 1.1.1.1"),
    ("ipv6", lambda: f"nc -z -w3 {INTERNET_V6[0]} {INTERNET_V6[1]}"),
]


def assert_sealed(juju: jubilant.Juju) -> None:
    for name, command in BLOCKED:
        assert not succeeds(juju, PROBE, command()), f"the app reached the internet over {name}"
    assert not succeeds(juju, "charm", connects(*INTERNET)), "the charm reached the internet"


def test_the_internet_is_blocked(juju: jubilant.Juju) -> None:
    assert_sealed(juju)


def test_the_tunnel_and_the_cluster_are_reachable(juju: jubilant.Juju) -> None:
    assert succeeds(juju, PROBE, f"ping -c1 -W3 {TUNNEL_GATEWAY}"), "the tunnel is down"
    assert succeeds(juju, PROBE, f"{DIG} +short +tries=2 kubernetes.default.svc.cluster.local")


def test_the_charm_still_reaches_kubernetes_and_juju(juju: jubilant.Juju) -> None:
    host = "$KUBERNETES_SERVICE_HOST"
    assert succeeds(juju, "charm", connects(host, 443)), "the charm lost the API server"
    juju.exec("true", unit=f"{PROBE}/0")
    address, port = api_server()
    assert succeeds(juju, "charm", connects(address, port))


def test_the_app_cannot_change_the_rules(juju: jubilant.Juju) -> None:
    flush = run(juju, PROBE, "iptables -F CHARMARR-KILL-SWITCH && iptables -P OUTPUT ACCEPT")
    assert flush.returncode != 0
    assert_sealed(juju)


def test_running_the_script_again_changes_nothing(juju: jubilant.Juju) -> None:
    before = run(juju, "vpn-route-sidecar", "iptables -S; ip6tables -S").stdout

    again = run(juju, "vpn-route-sidecar", "sh -eu /config/killswitch.sh")

    assert again.returncode == 0, again.stderr
    assert run(juju, "vpn-route-sidecar", "iptables -S; ip6tables -S").stdout == before


def test_a_new_gateway_pod_keeps_the_pod_sealed(juju: jubilant.Juju) -> None:
    subprocess.run(
        ["kubectl", "-n", juju.model or "", "delete", "pod", f"{GLUETUN}-0", "--wait=true"],
        check=True,
        timeout=300,
    )
    juju.wait(lambda s: jubilant.all_agents_idle(s, GLUETUN), timeout=600, delay=5)

    juju.wait(
        lambda _: succeeds(juju, PROBE, f"ping -c1 -W3 {TUNNEL_GATEWAY}"), timeout=300, delay=5
    )
    assert_sealed(juju)


def test_a_broken_tunnel_does_not_leak(juju: jubilant.Juju) -> None:
    # The worst case: no tunnel, and a default route straight out of the pod.
    broken = run(
        juju,
        "vpn-route-sidecar",
        "ip link del vxlan0; "
        "gw=$(ip route | awk '/ via / {print $3; exit}'); ip route replace default via $gw",
    )
    assert run(juju, PROBE, "ip route show default").stdout.strip(), broken.stderr

    assert_sealed(juju)


def test_health_checks_still_pass(juju: jubilant.Juju) -> None:
    pod = kube(juju, "get", "pod", POD)
    charm = next(c for c in pod["status"]["containerStatuses"] if c["name"] == "charm")
    assert charm["restartCount"] == 0
    assert charm["ready"]


def test_without_a_gateway_the_firewall_goes(juju: jubilant.Juju) -> None:
    juju.remove_relation(f"{PROBE}:vpn-gateway", f"{GLUETUN}:vpn-gateway")

    def open_again(status: jubilant.Status) -> bool:
        pod = kube(juju, "get", "pod", POD)
        return (
            "vpn-route-init" not in [c["name"] for c in pod["spec"].get("initContainers") or []]
            and jubilant.all_active(status, PROBE)
            and jubilant.all_agents_idle(status, PROBE)
        )

    juju.wait(open_again, timeout=600, delay=5)
    assert succeeds(juju, PROBE, f"nc -z -w3 {INTERNET[0]} {INTERNET[1]}")
    configmaps = kube(juju, "get", "configmap")["items"]
    assert not [c for c in configmaps if c["metadata"]["name"].startswith(f"{PROBE}-gateway")]
