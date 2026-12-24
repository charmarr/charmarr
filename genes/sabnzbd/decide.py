# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import secrets

from pydantic import SecretStr

from arrna import Desired, Identity, Peers, Unknown
from arrna.effects import (
    EnsureOwner,
    EnsureUser,
    HttpProbe,
    Metrics,
    MetricSample,
    OpenPorts,
    ReadyCheck,
    RunService,
    Watch,
)
from arrna.ports import Http, PortError
from genes.download_clients.facts import DownloadClientRequest
from genes.download_clients.offer import offer
from genes.ingress.facts import UrlBase
from genes.sabnzbd.effects import SabConfig, SabIni
from genes.sabnzbd.facts import Queue, QueueItem, SabApi, SabKey, SabSettings
from genes.storage_client.facts import RunAs
from genes.vpn_client.facts import EgressAllowed, EgressSettings

API_KEY = "api-key"
CONTAINER = "sabnzbd"
EXPORTER = "sabnzbd-exporter"
PORT = 8080
EXPORTER_PORT = 9387
CONFIG = "/config"
INI = f"{CONFIG}/sabnzbd.ini"
# LinuxServer installs its dependencies in /lsiopy, where /usr/bin/python3 does not look.
COMMAND = f"/lsiopy/bin/python3 /app/sabnzbd/SABnzbd.py -f {INI}"
HEALTH = "/api?mode=version&output=json"
FOLDERS = {
    "complete_dir": "/data/usenet/complete",
    "download_dir": "/data/usenet/incomplete",
}
# Relative to the complete folder.
CATEGORY_FOLDERS = {
    "radarr": "movies",
    "sonarr": "tv",
    "lidarr": "music",
    "readarr": "books",
    "whisparr": "xxx",
}
MEGABYTE = 1024 * 1024


def new_key() -> SabKey:
    return SabKey(api_key=SecretStr(secrets.token_hex(16)))


def host_whitelist(app: str, extra: str) -> str:
    """The hosts SABnzbd answers to: itself and localhost, and the ones the user adds."""
    extra = extra.strip()
    if extra == "*":
        return "*"
    return ", ".join([app, "localhost", *([extra] if extra else [])])


def sab_api(key: SabKey, http: Http) -> SabApi | Unknown:
    api = SabApi(url=f"http://localhost:{PORT}", key=key.api_key)
    try:
        api.call(http, "queue", start="0", limit="1")
    except PortError:
        return Unknown(reason="Waiting for workload")
    return api


def workload(
    me: Identity,
    key: SabKey,
    base: UrlBase,
    run: RunAs,
    settings: SabSettings,
    allowed: EgressAllowed,
) -> Desired:
    """Not run without `allowed`, so the app never runs outside the VPN unless unsafe-mode is on."""
    whitelist = host_whitelist(me.app, settings.host_whitelist)
    # SABnzbd reads these only when it starts.
    read_at_start = (key.api_key, base.path, whitelist)
    return Desired.of(
        EnsureOwner(container=CONTAINER, path=CONFIG, uid=run.uid, gid=run.gid),
        EnsureUser(container=CONTAINER, name="sab", uid=run.uid, gid=run.gid, home=CONFIG),
        SabIni(
            container=CONTAINER,
            path=INI,
            service=CONTAINER,
            api_key=key.api_key,
            url_base=base.path,
            host_whitelist=whitelist,
            port=PORT,
            uid=run.uid,
            gid=run.gid,
        ),
        RunService(
            container=CONTAINER,
            name=CONTAINER,
            command=COMMAND,
            environment={"HOME": CONFIG, "TZ": settings.timezone},
            uid=run.uid,
            gid=run.gid,
            restart_on=read_at_start,
        ),
        Watch(
            container=CONTAINER,
            name=CONTAINER,
            probe=HttpProbe(port=PORT, path=HEALTH),
            restart_on=read_at_start,
        ),
        offer(me, client="sabnzbd", port=PORT, credential=API_KEY, base_path=base.path),
    )


def ports() -> Desired:
    return Desired.of(OpenPorts(ports=(PORT,)))


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(
            container=CONTAINER, name=f"{CONTAINER}-ready", url=f"http://localhost:{PORT}{HEALTH}"
        )
    )


def configure(api: SabApi, requests: Peers[DownloadClientRequest]) -> Desired:
    """A category for each media manager, named as it is, filed under its kind of media."""
    categories = {
        p.data.instance_name: CATEGORY_FOLDERS.get(p.data.manager, "other") for p in requests.ready
    }
    return Desired.of(SabConfig(api=api, folders=FOLDERS, categories=categories))


# --- metrics


def exporter(api: SabApi, base: UrlBase) -> Desired:
    return Desired.of(
        RunService(
            container=EXPORTER,
            name=EXPORTER,
            command="python /sabnzbd_exporter.py",
            environment={
                "SABNZBD_BASEURLS": f"http://localhost:{PORT}{base.prefix}",
                "SABNZBD_APIKEYS": api.key,
                "METRICS_PORT": str(EXPORTER_PORT),
            },
        ),
        ReadyCheck(
            container=EXPORTER,
            name=f"{EXPORTER}-ready",
            url=f"http://localhost:{EXPORTER_PORT}/metrics",
        ),
    )


def unsafe_gauge(settings: EgressSettings) -> Desired:
    return Desired.of(
        Metrics(
            name="charmarr_unsafe_mode_enabled",
            help=(
                "1 when the download client is configured to accept traffic "
                "without a vpn-gateway relation (config: unsafe-mode=true), "
                'else 0. Combine with charmarr_relation_bound{relation="vpn-gateway"} '
                "to detect usenet traffic outside the tunnel."
            ),
            samples=(MetricSample(value=1.0 if settings.unsafe_mode else 0.0),),
        )
    )


def queue(api: SabApi, http: Http) -> Queue:
    try:
        slots = (api.call(http, "queue") or {}).get("queue", {}).get("slots", [])
    except PortError:
        return Queue()
    return Queue(
        items=tuple(
            QueueItem(
                title=str(slot.get("filename", "")),
                status=str(slot.get("status", "")),
                category=str(slot.get("cat", "")),
                size=_bytes(slot.get("mb")),
                left=_bytes(slot.get("mbleft")),
            )
            for slot in slots
        )
    )


def _bytes(megabytes: object) -> float:
    """SABnzbd gives sizes as strings of megabytes."""
    try:
        return float(str(megabytes)) * MEGABYTE
    except ValueError:
        return 0.0


def queue_gauges(queue: Queue) -> Desired:
    """One series per queued item, so dashboards can show what is downloading."""
    if not queue.items:
        return Desired()

    def samples(field: str) -> tuple[MetricSample, ...]:
        return tuple(
            MetricSample(
                value=getattr(item, field),
                labels={"title": item.title, "status": item.status, "category": item.category},
            )
            for item in queue.items
        )

    return Desired.of(
        Metrics(
            name="charmarr_queue_item_size_bytes",
            help="Total size in bytes of a currently queued NZB.",
            samples=samples("size"),
        ),
        Metrics(
            name="charmarr_queue_item_remaining_bytes",
            help="Bytes remaining to download for a currently queued NZB.",
            samples=samples("left"),
        ),
    )
