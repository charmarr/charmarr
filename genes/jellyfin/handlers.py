# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging

from arrna.ports import Files, Http
from genes.jellyfin import config
from genes.jellyfin.client import Jellyfin
from genes.jellyfin.effects import CompleteWizard, SyncLibraries, SystemXml

logger = logging.getLogger(__name__)

COLLECTIONS = {"movies": "movies", "shows": "tvshows"}


def system_xml(effect: SystemXml, files: Files) -> bool:
    current = files.read(effect.container, effect.path)
    if current is None:
        return False
    wanted = config.enable_metrics(current)
    if wanted == current:
        return False
    # Pebble writes as root unless told otherwise, and Jellyfin fails to start on a file it
    # cannot write.
    files.write(effect.container, effect.path, wanted, uid=effect.uid, gid=effect.gid, mode=0o644)
    logger.info("Enabled the Jellyfin metrics endpoint")
    return True


def complete_wizard(effect: CompleteWizard, http: Http) -> bool:
    jellyfin = Jellyfin(http)
    if jellyfin.wizard_completed():
        return False
    jellyfin.complete_wizard(
        effect.username.get_secret_value(), effect.password.get_secret_value()
    )
    return True


def sync_libraries(effect: SyncLibraries, http: Http) -> bool:
    jellyfin = Jellyfin(http, effect.api.url, token=effect.api.key.get_secret_value())
    existing = jellyfin.locations()
    changed = False
    for library in effect.libraries:
        if library.path in existing:
            continue
        jellyfin.create_library(library.name, COLLECTIONS[library.kind], library.path)
        changed = True
    return changed
