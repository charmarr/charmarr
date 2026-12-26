# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
import secrets
import string
from urllib.parse import urlsplit

from pydantic import SecretStr

from arrna import Blocked, Desired, Identity, Peer, Peers, Previous, Unknown, Waiting
from arrna.effects import (
    EnsureOwner,
    HttpProbe,
    Metrics,
    MetricSample,
    OpenPorts,
    Publish,
    ReadyCheck,
    RunService,
    Watch,
)
from arrna.ports import Files, Http, PortError
from genes.media_manager.facts import MediaManagerData
from genes.media_server.facts import MediaServerData
from genes.seerr import config
from genes.seerr.client import Seerr, jellyfin_id
from genes.seerr.effects import ManagerServers, SettingsJson, SetUpWithJellyfin
from genes.seerr.facts import (
    CONFIG,
    CONTAINER,
    PORT,
    SERVICE,
    SETTINGS_JSON,
    URL,
    ApiKey,
    ManagerServer,
    MediaManagerRequest,
    RelatedJellyfin,
    RequestCounts,
    SeerrApi,
    SeerrSettings,
    ServerMatch,
    Setup,
)
from genes.storage_client.facts import RunAs

logger = logging.getLogger(__name__)

MEDIA_MANAGERS = "media-manager"
SETUP_IN_UI = "Complete setup in web UI"
_ALPHABET = string.ascii_lowercase + string.digits


def new_key(previous: Previous[ApiKey], files: Files) -> ApiKey | Unknown:
    """Seerr makes the first key, so the charm adopts it. A replacement is made here."""
    if previous.value is not None:
        return ApiKey(api_key=SecretStr("".join(secrets.choice(_ALPHABET) for _ in range(32))))
    key = config.api_key(files.read(CONTAINER, SETTINGS_JSON))
    if key is None:
        return Unknown(reason="Waiting for Seerr to write its API key")
    return ApiKey(api_key=SecretStr(key))


def observe_setup(http: Http, files: Files) -> Setup | Unknown:
    try:
        initialized = Seerr(http).initialized()
    except PortError:
        return Unknown(reason="Waiting for workload")
    content = files.read(CONTAINER, SETTINGS_JSON)
    return Setup(
        initialized=initialized,
        server=config.media_server(content),
        jellyfin_id=config.jellyfin_server_id(content),
    )


def observe_jellyfin(
    setup: Setup | Unknown, servers: Peers[MediaServerData], http: Http
) -> RelatedJellyfin:
    """Not a reason to wait: a Jellyfin that does not answer may only be restarting."""
    if isinstance(setup, Unknown) or not setup.initialized or setup.jellyfin_id is None:
        return RelatedJellyfin()
    peer = next((p for p in servers.ready if p.data.server == "jellyfin"), None)
    if peer is None:
        return RelatedJellyfin()
    return RelatedJellyfin(server_id=jellyfin_id(http, peer.data.api_url))


def observe_requests(api: SeerrApi | Unknown, http: Http) -> RequestCounts:
    """Not a reason to wait: the metrics just have no sample while Seerr cannot say."""
    if isinstance(api, Unknown):
        return RequestCounts()
    try:
        found = Seerr(http, api.key.get_secret_value()).request_counts()
    except PortError:
        return RequestCounts()
    numbers = tuple((k, float(v)) for k, v in found.items() if isinstance(v, int | float))
    return RequestCounts(counts=numbers)


def api(key: ApiKey, setup: Setup) -> SeerrApi:
    """`setup` is only known once Seerr answers."""
    return SeerrApi(url=URL, key=key.api_key)


def compatible(
    setup: Setup, servers: Peers[MediaServerData], jellyfin: RelatedJellyfin
) -> ServerMatch | Blocked:
    """Seerr binds its administrator to the media server that completed setup."""
    related = next((p.data.server for p in servers.ready if p.data.server), None)
    if related is None or setup.server is None or setup.server == related:
        return _same_jellyfin(setup, jellyfin)
    logger.error(
        "Seerr is set up against %s, so it cannot use %s. Relate %s again, or remove Seerr with "
        "its config storage and deploy it again against %s",
        setup.server,
        related,
        setup.server,
        related,
    )
    return Blocked(reason=f"Set up against {setup.server}, cannot switch to {related}")


def _same_jellyfin(setup: Setup, jellyfin: RelatedJellyfin) -> ServerMatch | Blocked:
    """A Jellyfin redeployed with fresh storage has a new Id, key and administrator."""
    if setup.jellyfin_id is None or jellyfin.server_id is None:
        return ServerMatch()
    if _plain_id(setup.jellyfin_id) == _plain_id(jellyfin.server_id):
        return ServerMatch()
    logger.error(
        "Seerr is set up against Jellyfin %s, but the related Jellyfin is %s. Its administrator "
        "and API key are gone with it. Remove Seerr with its config storage and deploy it again",
        setup.jellyfin_id,
        jellyfin.server_id,
    )
    return Blocked(reason="Jellyfin was replaced, redeploy Seerr with its storage")


def _plain_id(server_id: str) -> str:
    return server_id.replace("-", "").lower()


def workload(run: RunAs, settings: SeerrSettings, key: ApiKey | Unknown) -> Desired:
    # Seerr reads settings.json only when it starts. Before it has made a key there is nothing
    # to restart for.
    read_at_start = (key.api_key,) if isinstance(key, ApiKey) else ()
    effects = [
        EnsureOwner(container=CONTAINER, path=CONFIG, uid=run.uid, gid=run.gid),
        RunService(
            container=CONTAINER,
            name=SERVICE,
            command="/usr/local/bin/node /app/dist/index.js",
            environment={
                "HOME": CONFIG,
                "TZ": "Etc/UTC",
                "LOG_LEVEL": settings.log_level.upper(),
                "NODE_ENV": "production",
            },
            uid=run.uid,
            gid=run.gid,
            working_dir="/app",
            restart_on=read_at_start,
        ),
        Watch(
            container=CONTAINER,
            name=SERVICE,
            probe=HttpProbe(port=PORT, path="/api/v1/status"),
            restart_on=read_at_start,
        ),
        OpenPorts(ports=(PORT,)),
    ]
    if isinstance(key, ApiKey):
        effects.insert(
            1,
            SettingsJson(
                container=CONTAINER,
                path=SETTINGS_JSON,
                api_key=key.api_key,
                uid=run.uid,
                gid=run.gid,
            ),
        )
    return Desired.of(*effects)


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(container=CONTAINER, name=f"{CONTAINER}-ready", url=f"{URL}/api/v1/status")
    )


def offer(me: Identity) -> Desired:
    """Tell the media managers that a request manager uses them."""
    return Desired.of(
        Publish(
            endpoint=MEDIA_MANAGERS,
            model=MediaManagerRequest,
            values={"requester": "seerr", "instance_name": me.app},
        )
    )


def status(setup: Setup, ok: ServerMatch, servers: Peers[MediaServerData]) -> Desired:
    if setup.initialized or _jellyfin(servers) is not None:
        return Desired.of()
    return Desired.of(status=Waiting(reason=SETUP_IN_UI))


def bootstrap(
    api: SeerrApi, setup: Setup, ok: ServerMatch, servers: Peers[MediaServerData]
) -> Desired:
    """Setup against Jellyfin needs nobody. Plex needs its OAuth handshake, so a person."""
    peer = _jellyfin(servers)
    if setup.initialized or peer is None:
        return Desired.of()
    login = peer.secrets["credentials_secret_id"]
    hostname, port, use_ssl = _address(peer.data.api_url)
    return Desired.of(
        SetUpWithJellyfin(
            api=api,
            hostname=hostname,
            port=port,
            use_ssl=use_ssl,
            username=login["username"],
            password=login["password"],
        )
    )


def _jellyfin(servers: Peers[MediaServerData]) -> Peer[MediaServerData] | None:
    """The media server, if it is Jellyfin and shared its administrator's login."""
    return next(
        (
            p
            for p in servers.ready
            if p.data.server == "jellyfin" and "credentials_secret_id" in p.secrets
        ),
        None,
    )


def managers(
    api: SeerrApi, setup: Setup, ok: ServerMatch, peers: Peers[MediaManagerData]
) -> Desired:
    if not setup.initialized:
        return Desired.of()
    return Desired.of(
        *(
            ManagerServers(
                api=api,
                manager=kind,
                servers=tuple(_server(p) for p in peers.ready if p.data.manager == kind),
                # A manager whose data we cannot read yet may still be wanted.
                prune=not peers.pending,
            )
            for kind in ("radarr", "sonarr")
        )
    )


def _server(peer: Peer[MediaManagerData]) -> ManagerServer:
    data = peer.data
    hostname, port, use_ssl = _address(data.api_url)
    profile = data.quality_profiles[0] if data.quality_profiles else None
    return ManagerServer(
        name=data.instance_name,
        hostname=hostname,
        port=port,
        api_key=peer.secrets["api_key_secret_id"]["api-key"],
        use_ssl=use_ssl,
        is_4k=data.variant == "4k",
        is_anime=data.variant == "anime",
        directory=data.root_folders[0] if data.root_folders else "",
        profile_id=profile.id if profile else None,
        profile_name=profile.name if profile else "",
        base_path=data.base_path or None,
    )


def _address(url: str) -> tuple[str, int, bool]:
    parts = urlsplit(url)
    use_ssl = parts.scheme == "https"
    return parts.hostname or "localhost", parts.port or (443 if use_ssl else 80), use_ssl


def requests(counts: RequestCounts) -> Desired:
    """Backs the request-fulfillment SLO in crowsnest."""
    if not counts.counts:
        return Desired.of()
    return Desired.of(
        Metrics(
            name="charmarr_requests_total",
            help=(
                "Current count of seerr requests bucketed by status "
                "(pending, approved, processing, available, declined). "
                "Backs the request-fulfillment-availability SLO."
            ),
            samples=tuple(
                MetricSample(value=value, labels={"status": name}) for name, value in counts.counts
            ),
        )
    )
