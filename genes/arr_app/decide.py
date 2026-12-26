# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import secrets
import string

from pydantic import SecretStr

from arrna import Desired, Unknown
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
from genes.arr_app.effects import ConfigXml
from genes.arr_app.facts import Arr, ArrApi, ArrApiKey, ArrSettings
from genes.ingress.facts import UrlBase
from genes.storage_client.facts import RunAs

CONFIG = "/config"
_ALPHABET = string.ascii_lowercase + string.digits


def new_key() -> ArrApiKey:
    """32 lowercase letters and digits, the format the apps generate themselves."""
    return ArrApiKey(api_key=SecretStr("".join(secrets.choice(_ALPHABET) for _ in range(32))))


def local_url(arr: Arr, base: UrlBase) -> str:
    return f"http://localhost:{arr.port}{base.prefix}"


def arr_api(arr: Arr, key: ArrApiKey, base: UrlBase, http: Http) -> ArrApi | Unknown:
    api = ArrApi(url=local_url(arr, base), version=arr.api_version, key=key.api_key)
    try:
        api.call(http, "GET", "/config/host")
    except PortError:
        return Unknown(reason="Waiting for workload")
    return api


def workload(
    arr: Arr, key: ArrApiKey, base: UrlBase, run: RunAs, settings: ArrSettings
) -> Desired:
    # The app reads these only when it starts.
    read_at_start = (key.api_key, base.path, settings.log_level)
    return Desired.of(
        EnsureOwner(container=arr.container, path=CONFIG, uid=run.uid, gid=run.gid),
        EnsureUser(container=arr.container, name=arr.name, uid=run.uid, gid=run.gid, home=CONFIG),
        ConfigXml(
            container=arr.container,
            path=f"{CONFIG}/config.xml",
            api_key=key.api_key,
            url_base=base.path,
            port=arr.port,
            log_level=settings.log_level,
            uid=run.uid,
            gid=run.gid,
        ),
        RunService(
            container=arr.container,
            name=arr.name,
            command=arr.command,
            environment={
                "HOME": CONFIG,
                "TZ": settings.timezone,
                # The image points it at a folder that only exists when s6 starts the app.
                "TMPDIR": "/tmp",
            },
            uid=run.uid,
            gid=run.gid,
            restart_on=read_at_start,
        ),
        Watch(
            container=arr.container,
            name=arr.name,
            probe=HttpProbe(port=arr.port, path=f"{base.prefix}/ping"),
            restart_on=read_at_start,
        ),
        OpenPorts(ports=(arr.port,)),
    )


def readiness(arr: Arr, base: UrlBase) -> Desired:
    return Desired.of(
        ReadyCheck(
            container=arr.container,
            name=f"{arr.container}-ready",
            url=f"{local_url(arr, base)}/ping",
        )
    )
