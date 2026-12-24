# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from typing import Any

from arrna import EffectFailed
from arrna.ports import Files, Http, PortError
from genes.seerr import config
from genes.seerr.client import Seerr
from genes.seerr.effects import ManagerServers, SettingsJson, SetUpWithJellyfin
from genes.seerr.facts import CONTAINER, SETTINGS_JSON, ManagerServer

logger = logging.getLogger(__name__)

# What Seerr accepts when a server is saved. It answers with more, such as the id.
_FIELDS = (
    "name",
    "hostname",
    "port",
    "apiKey",
    "useSsl",
    "is4k",
    "isAnime",
    "isDefault",
    "activeProfileId",
    "activeProfileName",
    "activeDirectory",
    "minimumAvailability",
    "enableScan",
    "enableAutomaticSearch",
    "externalUrl",
    "baseUrl",
    "enableSeasonFolders",
)


def settings_json(effect: SettingsJson, files: Files) -> bool:
    current = files.read(effect.container, effect.path)
    if current is None:
        return False
    settings = config.parse(current)
    if settings is None:
        raise EffectFailed(f"{effect.path} is not valid JSON")
    wanted = effect.api_key.get_secret_value()
    if config.api_key(current) == wanted:
        return False
    files.write(
        effect.container,
        effect.path,
        config.with_api_key(settings, wanted),
        uid=effect.uid,
        gid=effect.gid,
        mode=0o644,
    )
    logger.info("Put the API key from Juju into Seerr's settings")
    return True


def set_up_with_jellyfin(effect: SetUpWithJellyfin, http: Http, files: Files) -> bool:
    """Every step reads first, so an interrupted setup continues where it stopped."""
    seerr = Seerr(http, effect.api.key.get_secret_value())
    if seerr.initialized():
        return False
    if config.media_server(files.read(CONTAINER, SETTINGS_JSON)) is None:
        seerr.set_up_with_jellyfin(
            effect.hostname,
            effect.port,
            effect.use_ssl,
            effect.username.get_secret_value(),
            effect.password.get_secret_value(),
        )
    libraries = seerr.sync_jellyfin_libraries()
    if libraries:
        seerr.enable_jellyfin_libraries([str(library["id"]) for library in libraries])
    seerr.initialize()
    logger.info("Set Seerr up against Jellyfin with %d libraries enabled", len(libraries))
    return True


def manager_servers(effect: ManagerServers, http: Http) -> bool:
    seerr = Seerr(http, effect.api.key.get_secret_value())
    kind = effect.manager
    wanted = {server.name: server for server in effect.servers}
    failures: list[str] = []
    changed = False

    current = seerr.servers(kind)
    if effect.prune:
        for found in [s for s in current if s["name"] not in wanted]:
            what = f"remove {found['name']}"
            if _try(failures, what, seerr.delete_server, kind, found["id"]):
                current.remove(found)
                changed = True

    for name, server in wanted.items():
        existing = next((s for s in current if s["name"] == name), None)
        desired = _config(effect.manager, server, existing, current)
        if existing is None:
            if _try(failures, f"add {name}", seerr.add_server, kind, desired):
                current.append(desired)
                changed = True
        elif any(existing.get(key) != value for key, value in desired.items()):
            update = (seerr.update_server, kind, existing["id"], desired)
            changed |= _try(failures, f"update {name}", *update)

    changed |= _ensure_defaults(seerr, kind, failures)
    if failures:
        raise EffectFailed(f"Could not {', '.join(failures)} in Seerr")
    return changed


def _config(
    manager: str,
    server: ManagerServer,
    existing: dict[str, Any] | None,
    servers: list[dict[str, Any]],
) -> dict[str, Any]:
    """What a person chose in Seerr for a server that exists, such as its default profile, stays."""

    def keep(key: str, default: Any) -> Any:
        return existing.get(key, default) if existing else default

    default_taken = any(
        s.get("isDefault") and bool(s.get("is4k")) == server.is_4k
        for s in servers
        if s["name"] != server.name
    )
    desired: dict[str, Any] = {
        "name": server.name,
        "hostname": server.hostname,
        "port": server.port,
        "apiKey": server.api_key.get_secret_value(),
        "useSsl": server.use_ssl,
        "is4k": server.is_4k,
        "isAnime": server.is_anime,
        "activeDirectory": server.directory,
        "activeProfileId": keep("activeProfileId", server.profile_id),
        "activeProfileName": keep("activeProfileName", server.profile_name),
        "minimumAvailability": keep("minimumAvailability", "released"),
        "isDefault": keep("isDefault", not default_taken),
        "enableScan": keep("enableScan", True),
        "enableAutomaticSearch": keep("enableAutomaticSearch", True),
        "externalUrl": keep("externalUrl", ""),
    }
    if server.base_path:
        desired["baseUrl"] = server.base_path
    if manager == "sonarr":
        desired["enableSeasonFolders"] = keep("enableSeasonFolders", True)
    return desired


def _ensure_defaults(seerr: Seerr, kind: str, failures: list[str]) -> bool:
    """Each tier, 4K and not, has a default server as long as it has a server."""
    servers = seerr.servers(kind)
    changed = False
    for is_4k in (False, True):
        tier = [s for s in servers if bool(s.get("is4k")) == is_4k]
        if not tier or any(s.get("isDefault") for s in tier):
            continue
        first = tier[0]
        desired = {key: value for key, value in first.items() if key in _FIELDS}
        desired["isDefault"] = True
        what = f"make {first['name']} the default"
        changed |= _try(failures, what, seerr.update_server, kind, first["id"], desired)
    return changed


def _try(failures: list[str], what: str, call: Any, *args: Any) -> bool:
    """One server failing must not keep the others from being set up."""
    try:
        call(*args)
    except PortError as e:
        logger.warning("Seerr could not %s: %s", what, e)
        failures.append(what)
        return False
    logger.info("Seerr: %s", what)
    return True
