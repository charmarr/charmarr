# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Desired, Identity, Unknown
from arrna.effects import HttpProbe, OpenPorts, Publish, ReadyCheck, RunService, Watch
from arrna.ports import Http, PortError
from genes.flaresolverr.facts import (
    CONTAINER,
    HEALTH,
    METRICS_PORT,
    PORT,
    SERVICE,
    FlareSolverrSettings,
    Responding,
)
from genes.flaresolverr_client.facts import FlareSolverrData

ENDPOINT = "flaresolverr"


def observe(http: Http) -> Responding | Unknown:
    try:
        answer = http.request("GET", f"http://localhost:{PORT}{HEALTH}")
    except PortError:
        return Unknown(reason="Waiting for workload")
    if answer.status != 200:
        return Unknown(reason="Waiting for workload")
    return Responding()


def workload(settings: FlareSolverrSettings) -> Desired:
    return Desired.of(
        RunService(
            container=CONTAINER,
            name=SERVICE,
            command="python -u /app/flaresolverr.py",
            environment={
                "LOG_LEVEL": settings.log_level.upper(),
                "BROWSER_TIMEOUT": str(settings.timeout),
                "TZ": "UTC",
                "PROMETHEUS_ENABLED": "true",
                "PROMETHEUS_PORT": str(METRICS_PORT),
            },
        ),
        Watch(container=CONTAINER, name=SERVICE, probe=HttpProbe(port=PORT, path=HEALTH)),
        OpenPorts(ports=(PORT,)),
    )


def offer(me: Identity, _: Responding) -> Desired:
    url = f"http://{me.service_host}:{PORT}"
    return Desired.of(Publish(endpoint=ENDPOINT, model=FlareSolverrData, values={"url": url}))


def readiness() -> Desired:
    return Desired.of(
        ReadyCheck(
            container=CONTAINER, name=f"{CONTAINER}-ready", url=f"http://localhost:{PORT}{HEALTH}"
        ),
        ReadyCheck(
            container=CONTAINER,
            name=f"{CONTAINER}-metrics-ready",
            url=f"http://localhost:{METRICS_PORT}/metrics",
        ),
    )
