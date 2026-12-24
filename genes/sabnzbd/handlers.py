# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging

from arrna.ports import Exec, Files, Http, Services
from genes.sabnzbd import ini
from genes.sabnzbd.effects import SabConfig, SabIni

logger = logging.getLogger(__name__)

# How a command in a workload container reaches its Pebble, as for `Services.wake_command`.
PEBBLE = ("env", "PEBBLE_SOCKET=/charm/container/pebble.socket", "/charm/bin/pebble")


def sab_ini(effect: SabIni, files: Files, services: Services, exec_: Exec) -> bool:
    current = files.read(effect.container, effect.path)
    wanted = ini.edit(
        current,
        {
            "api_key": effect.api_key.get_secret_value(),
            "host": "0.0.0.0",
            "port": str(effect.port),
            "host_whitelist": effect.host_whitelist,
            "url_base": effect.url_base,
        },
    )
    if wanted == current:
        return False
    # SABnzbd may write its own settings back when it stops, which would undo ours.
    if current is not None and services.running(effect.container, effect.service):
        exec_.run(effect.container, (*PEBBLE, "stop", effect.service), timeout=60)
    files.write(effect.container, effect.path, wanted, uid=effect.uid, gid=effect.gid, mode=0o644)
    return True


def sab_config(effect: SabConfig, http: Http) -> bool:
    config = effect.api.call(http, "get_config")["config"]
    misc = config.get("misc", {})
    categories = {c["name"]: c.get("dir") for c in config.get("categories", [])}
    changed = False
    for keyword, folder in effect.folders.items():
        if misc.get(keyword) != folder:
            logger.info("Setting %s", keyword)
            effect.api.call(http, "set_config", section="misc", keyword=keyword, value=folder)
            changed = True
    for name, folder in effect.categories.items():
        if categories.get(name) != folder:
            logger.info("Setting category %s", name)
            effect.api.call(http, "set_config", section="categories", keyword=name, dir=folder)
            changed = True
    return changed
