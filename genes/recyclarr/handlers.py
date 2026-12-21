# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re

from arrna import EffectFailed
from arrna.ports import Exec, Files
from genes.recyclarr.facts import RecyclarrSync

BINARY = "/app/recyclarr/recyclarr"
CONFIGS = "/config/configs"
TIMEOUT = 120


def recyclarr_sync(effect: RecyclarrSync, exec: Exec, files: Files) -> bool:
    container = effect.container
    # Templates no longer asked for must stop syncing.
    _run(exec, container, ["rm", "-rf", CONFIGS])
    create = [BINARY, "config", "create"]
    for template in effect.templates:
        create += ["--template", template]
    _run(exec, container, create)
    for template in effect.templates:
        path = f"{CONFIGS}/{template}.yml"
        content = files.read(container, path)
        if content is None:
            raise EffectFailed(f"Recyclarr has no template {template}", needs_human=True)
        settings = point_at(content, effect.url, effect.api_key.get_secret_value())
        files.write(container, path, settings, uid=0, gid=0, mode=0o600)
    _run(exec, container, [BINARY, "sync"])
    return True


def point_at(config: str, url: str, key: str) -> str:
    """Replace a template's placeholders. Their text differs per app and release, the keys do not."""
    for name, value in (("base_url", url), ("api_key", key)):
        config = re.sub(
            rf"^(\s*){name}:.*$",
            lambda match, name=name, value=value: f"{match.group(1)}{name}: {value}",
            config,
            count=1,
            flags=re.MULTILINE,
        )
    return config


def _run(exec: Exec, container: str, command: list[str]) -> None:
    result = exec.run(container, command, timeout=TIMEOUT)
    if result.code != 0:
        raise EffectFailed(f"Recyclarr failed: {' '.join(command[1:3])} exited {result.code}")
