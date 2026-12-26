# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
from typing import Any

# settings.main.mediaServerType as Seerr encodes it. 4 is "not configured".
SERVER_TYPES = {1: "plex", 2: "jellyfin", 3: "emby"}


def parse(content: str | None) -> dict[str, Any] | None:
    if content is None:
        return None
    try:
        settings = json.loads(content)
    except json.JSONDecodeError:
        return None
    return settings if isinstance(settings, dict) else None


def api_key(content: str | None) -> str | None:
    settings = parse(content)
    key = ((settings or {}).get("main") or {}).get("apiKey")
    return key if isinstance(key, str) and key else None


def media_server(content: str | None) -> str | None:
    settings = parse(content)
    kind = ((settings or {}).get("main") or {}).get("mediaServerType")
    return SERVER_TYPES.get(kind) if isinstance(kind, int) else None


def jellyfin_server_id(content: str | None) -> str | None:
    settings = parse(content)
    found = ((settings or {}).get("jellyfin") or {}).get("serverId")
    return found if isinstance(found, str) and found else None


def with_api_key(settings: dict[str, Any], key: str) -> str:
    settings.setdefault("main", {})["apiKey"] = key
    return json.dumps(settings, indent=2)
