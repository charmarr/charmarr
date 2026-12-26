# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The whole stack as `terraform/charmarr` deploys it, and commands into its units.

Jellyfin is the media server: it sets itself and Seerr up with no step by a person. Plex
waits for a claim token forever. Crowsnest is left out: the module deploys it only with COS.
"""

import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable
from ipaddress import ip_network
from pathlib import Path
from typing import Any

import jubilant
import yaml

from genes.qbittorrent.config import stored_hash

ROOT = Path(__file__).resolve().parents[3]
WG_SERVER = ROOT / "charms/gluetun-k8s/tests/integration/wg-server.yaml"

CHARMS = {
    "storage": "charmarr-storage-k8s",
    "gluetun": "gluetun-k8s",
    "qbittorrent": "qbittorrent-k8s",
    "sabnzbd": "sabnzbd-k8s",
    "prowlarr": "prowlarr-k8s",
    "flaresolverr": "flaresolverr-k8s",
    "radarr": "radarr-k8s",
    "sonarr": "sonarr-k8s",
    "jellyfin": "jellyfin-k8s",
    "seerr": "seerr-k8s",
}
INGRESSES = ("arr-ingress", "jellyfin-ingress", "seerr-ingress")
ARRS = ("radarr", "sonarr")
CLIENTS = ("qbittorrent", "sabnzbd")
RELATIONS = [
    *((f"{a}:media-storage", "storage:media-storage") for a in (*CLIENTS, *ARRS, "jellyfin")),
    *((f"{a}:vpn-gateway", "gluetun:vpn-gateway") for a in (*CLIENTS, *ARRS, "prowlarr")),
    *((f"{a}:media-indexer", "prowlarr:media-indexer") for a in ARRS),
    ("prowlarr:flaresolverr", "flaresolverr:flaresolverr"),
    *((f"{a}:download-client", f"{c}:download-client") for a in ARRS for c in CLIENTS),
    *((f"{s}:media-manager", f"{a}:media-manager") for s in ("jellyfin", "seerr") for a in ARRS),
    ("seerr:media-server", "jellyfin:media-server"),
    *((f"{a}:ingress", "arr-ingress:ingress") for a in (*ARRS, "prowlarr", *CLIENTS)),
    ("jellyfin:ingress", "jellyfin-ingress:ingress"),
    ("seerr:ingress", "seerr-ingress:ingress"),
]
CONFIG: dict[str, dict[str, str]] = {
    "storage": {
        "backend-type": "storage-class",
        # csi-rawfile-default is ReadWriteOnce only. The charm defaults to ReadWriteMany.
        "storage-class": "csi-rawfile-default",
        "access-mode": "ReadWriteOnce",
        "size": "1Gi",
        "puid": "1000",
        "pgid": "1000",
        "cleanup-on-remove": "true",
    },
    "qbittorrent": {"credential-rotation": "monthly"},
    "sabnzbd": {"credential-rotation": "monthly"},
    "prowlarr": {"api-key-rotation": "monthly"},
    "radarr": {"api-key-rotation": "monthly"},
    "sonarr": {"api-key-rotation": "monthly"},
    "seerr": {"api-key-rotation": "monthly"},
}
ARR_API = {"radarr": "v3", "sonarr": "v3", "prowlarr": "v1"}


def provider_vpn() -> bool:
    """CI has a real VPN account. Without one, a WireGuard server in the model stands in."""
    return bool(os.environ.get("WIREGUARD_PRIVATE_KEY"))


def deploy_stack(juju: jubilant.Juju, *, packs: Path | None = None, channel: str = "") -> None:
    """Every app, from the packs if given, else from Charmhub, related as the module does."""
    key, gluetun = vpn(juju)
    for app, charm in CHARMS.items():
        config = gluetun if app == "gluetun" else CONFIG.get(app)
        if packs:
            juju.deploy(
                str(pack(packs, charm)),
                app=app,
                trust=True,
                resources=resources(charm),
                config=config,
            )
        else:
            juju.deploy(charm, app=app, channel=channel, trust=True, config=config)
    traefik = os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable")
    for app in INGRESSES:
        juju.deploy("traefik-k8s", app=app, channel=traefik, trust=True)
    secret = juju.add_secret("vpn-key", {"private-key": key})
    juju.cli("grant-secret", "vpn-key", "gluetun")
    juju.config("gluetun", {"wireguard-private-key-secret": str(secret)})
    for one, two in RELATIONS:
        juju.integrate(one, two)


def vpn(juju: jubilant.Juju) -> tuple[str, dict[str, str]]:
    """The WireGuard private key, and gluetun's config to reach the server it belongs to."""
    config = {"cluster-cidrs": cluster_cidrs()}
    if provider_vpn():
        return os.environ["WIREGUARD_PRIVATE_KEY"], config | {"vpn-provider": "protonvpn"}
    applied = kubectl(juju, "apply", "-f", str(WG_SERVER))
    assert applied.returncode == 0, applied.stderr
    ready = kubectl(juju, "wait", "--for=condition=ready", "pod/wg-server", "--timeout=300s")
    assert ready.returncode == 0, kubectl(juju, "describe", "pod", "wg-server").stdout
    pod = json.loads(kubectl(juju, "get", "pod", "wg-server", "-o", "json").stdout)
    return in_server(juju, "cat /keys/client"), config | {
        "vpn-provider": "custom",
        "vpn-endpoint-ip": pod["status"]["podIP"],
        "wireguard-public-key": in_server(juju, "/tmp/wg pubkey < /keys/server"),
        "wireguard-addresses": "100.64.0.2/32",
    }


def in_server(juju: jubilant.Juju, command: str) -> str:
    done = kubectl(juju, "exec", "wg-server", "--", "sh", "-c", command)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def kubectl(juju: jubilant.Juju, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "-n", juju.model or "", *args], capture_output=True, text=True, timeout=330
    )


def cluster_cidrs() -> str:
    """The pod and service networks this cluster uses: ck8s and the CI runners differ."""

    def kube(*args: str) -> dict[str, Any]:
        done = subprocess.run(
            ["kubectl", *args, "-o", "json"], check=True, capture_output=True, text=True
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


def pack(packs: Path, charm: str) -> Path:
    found = sorted(packs.glob(f"{charm}_*.charm"))
    assert found, f"no {charm}_*.charm in {packs}"
    return found[0]


def resources(charm: str) -> dict[str, str]:
    meta = yaml.safe_load((ROOT / "charms" / charm / "charmcraft.yaml").read_text())
    return {name: r["upstream-source"] for name, r in (meta.get("resources") or {}).items()}


# Juju's provisioner sometimes fails once applying an app's storage, and retries it itself
# seconds later ("ensuring storage ... resource name may not be empty", Juju 3.6.28). The
# charm has not run yet, so it is not the charm's error.
JUJU_RETRIES = ("failed to update storage",)


def charm_error(status: jubilant.Status) -> bool:
    """Any error but the ones Juju retries by itself."""
    for app in status.apps.values():
        if app.app_status.current == "error" and not app.app_status.message.startswith(
            JUJU_RETRIES
        ):
            return True
        for unit in app.units.values():
            if "error" in (unit.workload_status.current, unit.juju_status.current):
                return True
    return False


def settle(juju: jubilant.Juju, *, timeout: float = 1800, errors_fail: bool = True) -> None:
    """All agents quiet and every app active. Any error ends the wait, unless told otherwise."""
    juju.wait(
        lambda s: jubilant.all_active(s) and jubilant.all_agents_idle(s),
        error=charm_error if errors_fail else None,
        timeout=timeout,
        delay=5,
        successes=3,
    )


def started(juju: jubilant.Juju, *, timeout: float = 1200) -> None:
    """Every unit has run its hooks: each agent idle, or stuck in a hook that failed."""

    def done(status: jubilant.Status) -> bool:
        units = [u for a in status.apps.values() for u in a.units.values()]
        return len(units) == len(status.apps) and all(
            u.juju_status.current in ("idle", "error") for u in units
        )

    juju.wait(done, timeout=timeout, delay=5, successes=3)


def run(juju: jubilant.Juju, app: str, command: str) -> str:
    """A shell command in the app's charm container, which mounts the workload's storage too."""
    return juju.exec(command, unit=f"{app}/0").stdout


def arr_settings(juju: jubilant.Juju, app: str) -> dict[str, str]:
    xml = run(juju, app, "cat /config/config.xml")
    found = dict(re.findall(r"<(ApiKey|UrlBase|Port)>([^<]*)</", xml))
    return {"key": found["ApiKey"], "base": found.get("UrlBase", ""), "port": found["Port"]}


def arr(juju: jubilant.Juju, app: str, path: str) -> Any:
    """A GET on a Servarr app's own API, with the key from its own config."""
    settings = arr_settings(juju, app)
    base = f"http://localhost:{settings['port']}{settings['base']}/api/{ARR_API[app]}"
    return curl(juju, app, f"{base}/{path}", f"X-Api-Key: {settings['key']}")


def curl(juju: jubilant.Juju, app: str, url: str, *headers: str) -> Any:
    command = ["curl", "-sf", "--max-time", "20", *(f"-H {shlex.quote(h)}" for h in headers)]
    # Juju runs this through a shell, which would cut a URL at its first `&`.
    return json.loads(run(juju, app, " ".join([*command, shlex.quote(url)])))


def jellyfin_key(juju: jubilant.Juju) -> str:
    """The first API key in Jellyfin's database. The charm makes it and Seerr uses it."""
    # Read-only, so a wrong path fails instead of making an empty database.
    query = (
        "import glob, sqlite3; "
        "db = glob.glob('/config/data/**/jellyfin.db', recursive=True)[0]; "
        "rows = sqlite3.connect(f'file:{db}?mode=ro', uri=True).execute("
        "'select AccessToken from ApiKeys order by Id'); "
        "print(rows.fetchone()[0])"
    )
    return run(juju, "jellyfin", f"python3 -c {shlex.quote(query)}").strip()


def line(juju: jubilant.Juju, app: str, path: str, start: str) -> str:
    """What follows `start` on the line of a file that begins with it."""
    found = [x for x in run(juju, app, f"cat {path}").splitlines() if x.startswith(start)]
    assert found, f"{app} has no {start!r} in {path}"
    return found[0].removeprefix(start).strip()


def qbittorrent_hash(juju: jubilant.Juju) -> str | None:
    """The WebUI password hash, where qBittorrent 5.3 keeps it or where it was before."""
    conf = run(juju, "qbittorrent", "cat /config/qBittorrent/config/qBittorrent.conf")
    # qBittorrent quotes the value when it writes the file itself, the charm does not.
    found = stored_hash(conf)
    return found.strip('"') if found else None


def keys(juju: jubilant.Juju) -> dict[str, str | None]:
    """The keys and logins each app works with, read from the app's own files, if it made them."""
    readers: dict[str, Callable[[], str | None]] = {
        **{app: lambda a=app: arr_settings(juju, a)["key"] for app in ARR_API},
        "sabnzbd": lambda: line(juju, "sabnzbd", "/config/sabnzbd.ini", "api_key = "),
        "qbittorrent": lambda: qbittorrent_hash(juju),
        "seerr": lambda: json.loads(run(juju, "seerr", "cat /app/config/settings.json"))["main"][
            "apiKey"
        ],
        "jellyfin": lambda: jellyfin_key(juju),
    }
    found: dict[str, str | None] = {}
    for app, read in readers.items():
        try:
            found[app] = read()
        except (AssertionError, jubilant.CLIError, jubilant.TaskError, KeyError, ValueError):
            found[app] = None
    return found


def check_download_clients(juju: jubilant.Juju) -> None:
    for app in ARRS:
        clients = sorted(c["name"] for c in arr(juju, app, "downloadclient"))
        assert clients == ["qbittorrent", "sabnzbd"], f"{app} download clients: {clients}"


def check_prowlarr(juju: jubilant.Juju) -> None:
    applications = sorted(a["name"] for a in arr(juju, "prowlarr", "applications"))
    assert applications == ["radarr", "sonarr"], f"prowlarr applications: {applications}"
    proxies = [p["implementation"] for p in arr(juju, "prowlarr", "indexerProxy")]
    assert proxies == ["FlareSolverr"], f"prowlarr proxies: {proxies}"


def check_jellyfin(juju: jubilant.Juju) -> None:
    folders = curl(
        juju,
        "jellyfin",
        "http://localhost:8096/Library/VirtualFolders",
        f'Authorization: MediaBrowser Token="{jellyfin_key(juju)}"',
    )
    kinds = sorted(f.get("CollectionType") for f in folders)
    assert kinds == ["movies", "tvshows"], f"jellyfin libraries: {folders}"


def check_seerr(juju: jubilant.Juju) -> None:
    public = curl(juju, "seerr", "http://localhost:5055/api/v1/settings/public")
    assert public["initialized"] is True, f"seerr is not set up: {public}"
    # Seerr's media server types: 1 Plex, 2 Jellyfin.
    assert public["mediaServerType"] == 2, f"seerr set up with {public['mediaServerType']}"
    settings = json.loads(run(juju, "seerr", "cat /app/config/settings.json"))
    header = f"X-Api-Key: {settings['main']['apiKey']}"
    for app in ARRS:
        servers = curl(juju, "seerr", f"http://localhost:5055/api/v1/settings/{app}", header)
        assert [s["name"] for s in servers] == [app], f"seerr {app} servers: {servers}"


def check_vpn(juju: jubilant.Juju) -> None:
    """qBittorrent's traffic leaves through gluetun's tunnel."""
    message = juju.status().apps["gluetun"].app_status.message
    assert message.startswith("VPN connected"), message

    def in_qbittorrent(command: str) -> str:
        return juju.ssh("qbittorrent/0", command, container="qbittorrent")

    route = in_qbittorrent("ip route get 1.1.1.1")
    assert " dev vxlan0 " in route, f"qbittorrent does not route through the gateway: {route}"
    if provider_vpn():
        # Compared here, never printed: the node's address must not reach the CI log.
        ip = "curl -s --max-time 20 https://api.ipify.org"
        assert in_qbittorrent(ip) != run(juju, "flaresolverr", ip), "the VPN keeps the node's IP"
    else:
        in_qbittorrent("ping -c1 -W5 100.64.0.1")


WIRING = (check_download_clients, check_prowlarr, check_jellyfin, check_seerr, check_vpn)


def dump(juju: jubilant.Juju) -> str:
    """What CI keeps of a failure: the status, and the end of every agent's log."""
    status = juju.cli("status", "--relations")
    log = juju.cli("debug-log", "--replay", "--no-tail").splitlines()[-500:]
    return f"{status}\n{'\n'.join(log)}"
