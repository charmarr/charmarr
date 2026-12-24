# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna import Desired, Identity, Unknown
from arrna.effects import (
    EnsureDir,
    EnsureOwner,
    EnsureUser,
    HttpProbe,
    OpenPorts,
    ReadyCheck,
    RunService,
    Watch,
)
from arrna.ports import Files, Http, PortError
from genes import media_server
from genes.media_server.facts import Libraries
from genes.plex.effects import ClaimServer, CreateLibrary, InternalUrl
from genes.plex.facts import (
    CONTAINER,
    DATA_DIR,
    EXPORTER,
    PORT,
    PREFERENCES,
    PlexApi,
    PlexSettings,
    PlexToken,
    PlexUp,
    Preferences,
    Sections,
)
from genes.storage_client.facts import RunAs

CONFIG = "/config"
# Plex's codecs need it, and the image's init system, which is not used here, makes it.
TEMP = "/run/plex-temp"
EXPORTER_PORT = 9594
EXPORTER_COMMAND = f"bundle exec puma -b tcp://0.0.0.0:{EXPORTER_PORT}"
# The image's init system is bypassed, so Plex starts directly.
COMMAND = '"/usr/lib/plexmediaserver/Plex Media Server"'
UNCLAIMED = "Set claim-token config (plex.tv/claim)"
CLAIMING = "Claiming server"


def workload(me: Identity, run: RunAs, settings: PlexSettings) -> Desired:
    return Desired.of(
        EnsureOwner(container=CONTAINER, path=CONFIG, uid=run.uid, gid=run.gid),
        EnsureDir(container=CONTAINER, path=DATA_DIR, uid=run.uid, gid=run.gid),
        EnsureDir(container=CONTAINER, path=TEMP, uid=run.uid, gid=run.gid),
        EnsureOwner(container=CONTAINER, path=TEMP, uid=run.uid, gid=run.gid),
        EnsureUser(container=CONTAINER, name="plex", uid=run.uid, gid=run.gid, home=CONFIG),
        RunService(
            container=CONTAINER,
            name=CONTAINER,
            command=COMMAND,
            environment={
                "HOME": CONFIG,
                "PLEX_MEDIA_SERVER_APPLICATION_SUPPORT_DIR": DATA_DIR,
                "TZ": settings.timezone,
            },
            uid=run.uid,
            gid=run.gid,
        ),
        Watch(container=CONTAINER, name=CONTAINER, probe=HttpProbe(port=PORT, path="/identity")),
        media_server.offer(me, server="plex", port=PORT),
    )


def ports() -> Desired:
    return Desired.of(OpenPorts(ports=(PORT,)))


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(
            container=CONTAINER,
            name=f"{CONTAINER}-ready",
            url=f"http://localhost:{PORT}/identity",
            timeout=5,
        )
    )


def plex_up(http: Http) -> PlexUp | Unknown:
    try:
        response = http.request("GET", f"http://localhost:{PORT}/identity")
    except PortError:
        return Unknown(reason="Waiting for workload")
    return PlexUp() if response.status < 400 else Unknown(reason="Waiting for workload")


def preferences(files: Files) -> Preferences:
    text = files.read(CONTAINER, PREFERENCES)
    return Preferences(text=None if text is None else SecretStr(text))


def token(up: PlexUp, prefs: Preferences, settings: PlexSettings) -> PlexToken | Unknown:
    """Not known until the server is claimed, which is what the status then says."""
    if prefs.online_token:
        return PlexToken(value=SecretStr(prefs.online_token))
    return Unknown(
        reason=CLAIMING if settings.claim_token.get_secret_value().strip() else UNCLAIMED
    )


def api(known: PlexToken) -> PlexApi:
    return PlexApi(url=f"http://localhost:{PORT}", token=known.value)


def claim(
    up: PlexUp, prefs: Preferences, settings: PlexSettings, known: PlexToken | Unknown
) -> Desired:
    """Claim once Plex has made its identity, and only while the server is unclaimed."""
    claim_token = settings.claim_token.get_secret_value().strip()
    if isinstance(known, PlexToken) or not claim_token or not prefs.machine_id:
        return Desired()
    return Desired.of(
        ClaimServer(container=CONTAINER, path=PREFERENCES, token=SecretStr(claim_token))
    )


def connections(me: Identity, prefs: Preferences) -> Desired:
    url = f"http://{me.service_host}:{PORT}"
    if prefs.text is None or url in prefs.connections:
        return Desired()
    return Desired.of(InternalUrl(container=CONTAINER, path=PREFERENCES, url=url))


def exporter(known: PlexToken) -> Desired:
    return Desired.of(
        RunService(
            container=EXPORTER,
            name=EXPORTER,
            command=EXPORTER_COMMAND,
            working_dir="/srv",
            environment={
                "PLEX_ADDR": f"http://localhost:{PORT}",
                "PLEX_TOKEN": known.value,
                "PORT": str(EXPORTER_PORT),
            },
        ),
        ReadyCheck(
            container=EXPORTER,
            name=f"{EXPORTER}-ready",
            url=f"http://localhost:{EXPORTER_PORT}/metrics",
        ),
    )


def sections(plex: PlexApi, http: Http) -> Sections:
    return Sections.parse(plex.call(http, "GET", "/library/sections"))


def libraries(wanted: Libraries, found: Sections, plex: PlexApi) -> Desired:
    """A library for each folder that has none. Existing ones are never touched."""
    return Desired.of(
        *(
            CreateLibrary(api=plex, name=lib.name, kind=lib.kind, path=lib.path)
            for lib in wanted.libraries
            if lib.path not in found.paths
        )
    )
