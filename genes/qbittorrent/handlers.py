# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
import logging
from typing import Any

from arrna import EffectFailed
from arrna.ports import Exec, Files, Http, Services
from genes.qbittorrent import config
from genes.qbittorrent.effects import QBittorrentConfig, QBittorrentSetup

logger = logging.getLogger(__name__)


def qbittorrent_config(effect: QBittorrentConfig, files: Files, services: Services) -> bool:
    current = files.read(effect.container, effect.path)
    password = effect.password.get_secret_value()
    wanted = dict(config.OPEN_SETTINGS)
    stored = config.stored_hash(current)
    if stored and config.password_matches(current, password):
        wanted[config.USERNAME] = effect.username
        wanted[config.PASSWORD] = stored
    elif not services.running(effect.container, effect.service):
        wanted[config.USERNAME] = effect.username
        wanted[config.PASSWORD] = config.generate_hash(password)
    updated = config.edit(current, wanted)
    if updated == current:
        return False
    files.write(effect.container, effect.path, updated, uid=effect.uid, gid=effect.gid, mode=0o644)
    logger.info("Reconciled qBittorrent config")
    return True


def qbittorrent_setup(effect: QBittorrentSetup, http: Http, run: Exec, files: Files) -> bool:
    send = _Sender(effect, run, files)
    changed = False

    password = effect.password.get_secret_value()
    if not config.password_matches(files.read(effect.container, effect.path), password):
        send(
            "/app/setPreferences",
            {
                "json": json.dumps(
                    {"web_ui_username": effect.username, "web_ui_password": password}
                )
            },
        )
        logger.info("Changed the WebUI login")
        changed = True

    current = effect.api.get(http, "/app/preferences")
    differing = {k: v for k, v in effect.preferences.items() if current.get(k) != v}
    if differing:
        send("/app/setPreferences", {"json": json.dumps(differing)})
        logger.info("Configured qBittorrent application settings")
        changed = True

    existing = effect.api.get(http, "/torrents/categories")
    for name, save_path in effect.categories.items():
        if name in existing:
            continue
        # 409 means it exists already, which is what was wanted.
        send("/torrents/createCategory", {"category": name, "savePath": save_path}, ok=(409,))
        logger.info("Created category %s with save path %s", name, save_path)
        changed = True
    return changed


class _Sender:
    """POSTs a form to qBittorrent from inside its container, which the HTTP port cannot send.

    Requests from the container itself need no login. The form goes in a file only root can
    read, so the password never shows in the container's process list.
    """

    FORM = "/tmp/charmarr-form"

    def __init__(self, effect: QBittorrentSetup, run: Exec, files: Files) -> None:
        self._effect = effect
        self._run = run
        self._files = files

    def __call__(self, path: str, form: dict[str, Any], ok: tuple[int, ...] = ()) -> None:
        container = self._effect.container
        command = ["curl", "-sS", "--max-time", "10", "-o", "/dev/null", "-w", "%{http_code}"]
        for name, value in form.items():
            file = f"{self.FORM}-{name}"
            self._files.write(container, file, str(value), uid=0, gid=0, mode=0o600)
            command += ["--data-urlencode", f"{name}@{file}"]
        command.append(f"{self._effect.api.url}{path}")
        try:
            result = self._run.run(container, command)
        finally:
            for name in form:
                self._files.remove(container, f"{self.FORM}-{name}")
        status = int(result.stdout) if result.stdout.strip().isdigit() else 0
        if result.code != 0 or not (200 <= status < 300 or status in ok):
            raise EffectFailed(f"qBittorrent answered {status or 'nothing'} to {path}")
