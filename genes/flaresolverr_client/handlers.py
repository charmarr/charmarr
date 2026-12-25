# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from typing import Any

from arrna.ports import Http, PortError
from genes.arr_app.facts import ArrApi
from genes.flaresolverr_client.facts import FlareProxy

logger = logging.getLogger(__name__)

IMPLEMENTATION = "FlareSolverr"
TAG = "flaresolverr"


def add_proxy(effect: FlareProxy, http: Http) -> bool:
    api = effect.api
    changed = False
    tag = next((t for t in api.call(http, "GET", "/tag") if t["label"] == TAG), None)
    if tag is None:
        tag = api.call(http, "POST", "/tag", {"label": TAG})
        changed = True
    wanted = _proxy(effect.url, tag["id"])
    found = _found(api, http)
    current = found[0] if found else None
    # A POST that timed out may still have been saved, and then added again.
    for duplicate in found[1:]:
        logger.info("Removing duplicate FlareSolverr proxy (id %s)", duplicate["id"])
        api.call(http, "DELETE", f"/indexerProxy/{duplicate['id']}")
        changed = True
    if current is None:
        logger.info("Adding FlareSolverr proxy")
        api.call(http, "POST", "/indexerProxy", wanted)
        return True
    if _host(current) == effect.url and tag["id"] in current["tags"]:
        return changed
    logger.info("Updating FlareSolverr proxy")
    answer = api.send(
        http, "PUT", f"/indexerProxy/{current['id']}", {**wanted, "id": current["id"]}
    )
    if answer.status == 400:
        # Prowlarr sometimes refuses an update of a proxy it made itself. A new one is accepted.
        logger.warning("Prowlarr refused the update, recreating the FlareSolverr proxy")
        api.call(http, "DELETE", f"/indexerProxy/{current['id']}")
        api.call(http, "POST", "/indexerProxy", wanted)
    elif answer.status >= 400:
        raise PortError(f"PUT /indexerProxy/{current['id']} answered {answer.status}")
    return True


def remove_proxy(effect: FlareProxy, http: Http) -> bool:
    found = _found(effect.api, http)
    for current in found:
        logger.info("Removing FlareSolverr proxy")
        effect.api.call(http, "DELETE", f"/indexerProxy/{current['id']}")
    return bool(found)


def _found(api: ArrApi, http: Http) -> list[dict[str, Any]]:
    """FlareSolverr proxies, oldest first."""
    proxies = api.call(http, "GET", "/indexerProxy")
    return sorted(
        (p for p in proxies if p["implementation"] == IMPLEMENTATION), key=lambda p: p["id"]
    )


def _host(proxy: dict[str, Any]) -> Any:
    return next((f.get("value") for f in proxy.get("fields", []) if f["name"] == "host"), None)


def _proxy(url: str, tag: int) -> dict[str, Any]:
    return {
        "name": IMPLEMENTATION,
        "implementation": IMPLEMENTATION,
        "configContract": "FlareSolverrSettings",
        "fields": [{"name": "host", "value": url}],
        "tags": [tag],
    }
