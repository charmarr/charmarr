# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""An *arr app: its API key, config.xml, service and readiness.

Provides `ArrApi` once the app answers, for the genes that configure it.
"""

from arrna import Action, Credential, Desired, Gene, Unknown
from arrna.ports import Http
from genes.arr_app import decide
from genes.arr_app.effects import ConfigXml
from genes.arr_app.facts import Arr, ArrApi, ArrApiKey, ArrSettings
from genes.arr_app.handlers import config_xml
from genes.ingress.facts import UrlBase
from genes.storage_client.facts import RunAs

API_KEY = "api-key"


def gene(arr: Arr) -> Gene:
    def arr_api(key: ArrApiKey, base: UrlBase, http: Http) -> ArrApi | Unknown:
        return decide.arr_api(arr, key, base, http)

    def workload(key: ArrApiKey, base: UrlBase, run: RunAs, settings: ArrSettings) -> Desired:
        return decide.workload(arr, key, base, run, settings)

    return Gene(
        name="arr_app",
        credentials=(
            Credential(
                label=API_KEY, fact=ArrApiKey, create=decide.new_key, rotation="api-key-rotation"
            ),
        ),
        observe=arr_api,
        decide=workload,
        handlers={ConfigXml: config_xml},
        actions=(Action(name="rotate-api-key", rotates=API_KEY),),
        containers=(arr.container,),
        storages=("config",),
    )


def readiness(arr: Arr) -> Gene:
    """The check Kubernetes uses to send traffic, on every unit."""

    def check(base: UrlBase) -> Desired:
        return decide.readiness(arr, base)

    return Gene(name="arr_readiness", decide=check, every_unit=True)


def run_as(*, uid: int, gid: int) -> Gene:
    """For an app with no shared storage, which runs as a fixed user."""

    def fixed() -> RunAs:
        return RunAs(uid=uid, gid=gid)

    return Gene(name="run_as", derive=fixed)
