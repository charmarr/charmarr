# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
import secrets

from pydantic import SecretStr

from arrna import Blocked, Desired, Identity, Previous, Unknown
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
from genes.jellyfin import config
from genes.jellyfin.client import Jellyfin
from genes.jellyfin.effects import CompleteWizard, SyncLibraries, SystemXml
from genes.jellyfin.facts import (
    ADMIN,
    ADMIN_PASSWORD_BYTES,
    ADMIN_USERNAME,
    API_KEY_APP,
    BINARY,
    CACHE,
    CONFIG,
    CONTAINER,
    DATA,
    FFMPEG,
    LOG,
    PORT,
    SERVICE,
    SYSTEM_XML,
    URL,
    WEB,
    AdminCredentials,
    ApiKey,
    JellyfinApi,
    JellyfinSettings,
    MetricsEnabled,
    Wizard,
)
from genes.media_server import Libraries
from genes.storage_client.facts import RunAs

logger = logging.getLogger(__name__)

SETUP_OUTSIDE = "Jellyfin was set up outside the charm"
BOOTSTRAPPING = "Bootstrapping Jellyfin"


def observe_wizard(http: Http) -> Wizard | Unknown:
    try:
        return Wizard(completed=Jellyfin(http).wizard_completed())
    except PortError:
        return Unknown(reason="Waiting for workload")


def observe_metrics(files: Files) -> MetricsEnabled:
    return MetricsEnabled(enabled=config.metrics_enabled(files.read(CONTAINER, SYSTEM_XML)))


def observe_api(key: ApiKey, http: Http) -> JellyfinApi | Unknown:
    try:
        Jellyfin(http).wizard_completed()
    except PortError:
        return Unknown(reason="Waiting for workload")
    return JellyfinApi(url=URL, key=key.api_key)


def new_admin(wizard: Wizard) -> AdminCredentials | Blocked:
    """Only a charm that runs the wizard knows the administrator's login."""
    if wizard.completed:
        logger.warning("%s, so it cannot make an API key and manages no libraries", SETUP_OUTSIDE)
        return Blocked(reason=SETUP_OUTSIDE)
    logger.info("Generated the Jellyfin admin credentials")
    return AdminCredentials(
        username=SecretStr(ADMIN_USERNAME),
        password=SecretStr(secrets.token_urlsafe(ADMIN_PASSWORD_BYTES)),
    )


def new_key(
    previous: Previous[ApiKey], admin: AdminCredentials, wizard: Wizard, http: Http
) -> ApiKey | Unknown:
    """Jellyfin makes the key, so the charm asks for one.

    A replacement is made with the old key, which still works after the admin password was
    changed in Jellyfin.
    """
    if not wizard.completed:
        return Unknown(reason=BOOTSTRAPPING)
    jellyfin = Jellyfin(http)
    if previous.value is not None:
        key = jellyfin.replace_key(API_KEY_APP, previous.value.api_key.get_secret_value())
    else:
        token = jellyfin.log_in(
            admin.username.get_secret_value(), admin.password.get_secret_value()
        )
        key = jellyfin.ensure_key(API_KEY_APP, token)
    return ApiKey(api_key=SecretStr(key))


def workload(run: RunAs, settings: JellyfinSettings, metrics: MetricsEnabled) -> Desired:
    # Jellyfin reads system.xml only when it starts.
    read_at_start = (metrics.enabled,)
    return Desired.of(
        EnsureOwner(container=CONTAINER, path=CONFIG, uid=run.uid, gid=run.gid),
        *(
            EnsureDir(container=CONTAINER, path=path, uid=run.uid, gid=run.gid)
            for path in (DATA, CACHE, LOG)
        ),
        EnsureUser(container=CONTAINER, name="jellyfin", uid=run.uid, gid=run.gid, home=CONFIG),
        SystemXml(container=CONTAINER, path=SYSTEM_XML, uid=run.uid, gid=run.gid),
        RunService(
            container=CONTAINER,
            name=SERVICE,
            command=f"{BINARY} --ffmpeg={FFMPEG}",
            environment={
                "HOME": CONFIG,
                "JELLYFIN_CONFIG_DIR": CONFIG,
                "JELLYFIN_DATA_DIR": DATA,
                "JELLYFIN_CACHE_DIR": CACHE,
                "JELLYFIN_LOG_DIR": LOG,
                "JELLYFIN_WEB_DIR": WEB,
                "TZ": settings.timezone,
            },
            uid=run.uid,
            gid=run.gid,
            restart_on=read_at_start,
        ),
        Watch(
            container=CONTAINER,
            name=SERVICE,
            probe=HttpProbe(port=PORT, path="/health"),
            restart_on=read_at_start,
        ),
        OpenPorts(ports=(PORT,)),
    )


def setup(wizard: Wizard, admin: AdminCredentials) -> Desired:
    """The wizard is several calls in order, so one effect does all of them."""
    if wizard.completed:
        return Desired.of()
    return Desired.of(
        CompleteWizard(container=CONTAINER, username=admin.username, password=admin.password)
    )


def libraries(api: JellyfinApi, wanted: Libraries) -> Desired:
    if not wanted.libraries:
        return Desired.of()
    return Desired.of(SyncLibraries(container=CONTAINER, api=api, libraries=wanted.libraries))


def offer(me: Identity, admin: AdminCredentials | Unknown | Blocked) -> Desired:
    """Request managers log in as the administrator, so they hear about the server only once
    the login exists. Without it, because a person ran the wizard, they get the address only."""
    if isinstance(admin, Unknown):
        return Desired.of()
    credential = ADMIN if isinstance(admin, AdminCredentials) else None
    return Desired.of(media_server.offer(me, server="jellyfin", port=PORT, credential=credential))


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(
            container=CONTAINER, name=f"{CONTAINER}-ready", url=f"http://localhost:{PORT}/health"
        )
    )
