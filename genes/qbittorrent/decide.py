# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import secrets

from pydantic import SecretStr

from arrna import Desired, Identity, Peers, Unknown
from arrna.effects import (
    EnsureOwner,
    EnsureUser,
    HttpProbe,
    OpenPorts,
    ReadyCheck,
    RunService,
    Watch,
)
from arrna.ports import Http, PortError
from genes.download_clients.facts import DownloadClientRequest
from genes.download_clients.offer import categories, offer
from genes.qbittorrent.effects import QBittorrentConfig, QBittorrentSetup
from genes.qbittorrent.facts import (
    CONFIG,
    CONFIG_FILE,
    CONTAINER,
    DOWNLOADS,
    EXPORTER,
    EXPORTER_PORT,
    LOGIN,
    PASSWORD_BYTES,
    PORT,
    SERVICE,
    USERNAME,
    Login,
    QBittorrentApi,
    QBittorrentSettings,
)
from genes.storage_client.facts import RunAs
from genes.vpn_client.facts import EgressAllowed

API = f"http://localhost:{PORT}/api/v2"
# The image ships the binary outside PATH, and moved it from /usr/bin to /app in 5.2, so the
# location is pinned here with the image.
COMMAND = "/app/qbittorrent-nox --profile=/config"
EXPORTER_COMMAND = "/go/bin/qbittorrent-exporter"

# Trash Guides' settings: one download folder, and automatic torrent management so that a
# category decides where a torrent goes.
PREFERENCES = {
    "save_path": DOWNLOADS,
    "auto_tmm_enabled": True,
    "torrent_changed_tmm_enabled": True,
    "category_changed_tmm_enabled": True,
    "save_path_changed_tmm_enabled": True,
}


def new_login() -> Login:
    return Login(
        username=SecretStr(USERNAME), password=SecretStr(secrets.token_urlsafe(PASSWORD_BYTES))
    )


def observe_api(http: Http) -> QBittorrentApi | Unknown:
    try:
        answer = http.request("GET", f"{API}/app/version")
    except PortError:
        return Unknown(reason="Waiting for workload")
    if answer.status != 200:
        return Unknown(reason="Waiting for workload")
    return QBittorrentApi(url=API)


def workload(
    me: Identity,
    login: Login,
    run: RunAs,
    settings: QBittorrentSettings,
    allowed: EgressAllowed,
) -> Desired:
    """Runs the app and tells the media managers about it.

    It needs `allowed`: a download client must never run outside the VPN unless the operator
    chose `unsafe-mode`. `allowed` is not read, but asking for it stops all of this while
    egress is blocked.
    """
    return Desired.of(
        EnsureOwner(container=CONTAINER, path=CONFIG, uid=run.uid, gid=run.gid),
        EnsureUser(container=CONTAINER, name="qbt", uid=run.uid, gid=run.gid, home=CONFIG),
        QBittorrentConfig(
            container=CONTAINER,
            path=CONFIG_FILE,
            service=SERVICE,
            username=login.username.get_secret_value(),
            password=login.password,
            uid=run.uid,
            gid=run.gid,
        ),
        RunService(
            container=CONTAINER,
            name=SERVICE,
            command=COMMAND,
            environment={"HOME": CONFIG, "TZ": settings.timezone},
            uid=run.uid,
            gid=run.gid,
        ),
        Watch(
            container=CONTAINER,
            name=SERVICE,
            probe=HttpProbe(port=PORT, path="/api/v2/app/version"),
        ),
        OpenPorts(ports=(PORT,)),
        offer(me, client="qbittorrent", port=PORT, credential=LOGIN),
    )


def setup(login: Login, peers: Peers[DownloadClientRequest], api: QBittorrentApi) -> Desired:
    return Desired.of(
        QBittorrentSetup(
            container=CONTAINER,
            api=api,
            path=CONFIG_FILE,
            username=login.username.get_secret_value(),
            password=login.password,
            preferences=PREFERENCES,
            categories=categories(peers, DOWNLOADS),
        )
    )


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(container=CONTAINER, name=f"{CONTAINER}-ready", url=f"{API}/app/version")
    )


def exporter(login: Login, api: QBittorrentApi) -> Desired:
    return Desired.of(
        RunService(
            container=EXPORTER,
            name=EXPORTER,
            command=EXPORTER_COMMAND,
            environment={
                "QBITTORRENT_BASE_URL": f"http://localhost:{PORT}",
                "QBITTORRENT_USERNAME": login.username,
                "QBITTORRENT_PASSWORD": login.password,
                "EXPORTER_PORT": str(EXPORTER_PORT),
            },
        ),
        ReadyCheck(
            container=EXPORTER,
            name=f"{EXPORTER}-ready",
            url=f"http://localhost:{EXPORTER_PORT}/metrics",
        ),
    )
