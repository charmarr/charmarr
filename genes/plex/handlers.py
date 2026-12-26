# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
import re
from urllib.parse import quote_plus, urlencode

from pydantic import SecretStr

from arrna import EffectFailed
from arrna.ports import Files, Http, PortError
from genes.plex import preferences
from genes.plex.effects import ClaimServer, CreateLibrary, InternalUrl
from genes.plex.facts import Preferences, Sections

logger = logging.getLogger(__name__)

CLAIM_API = "https://plex.tv/api/claim/exchange"
AGENTS = {"movies": "tv.plex.agents.movie", "shows": "tv.plex.agents.series"}
SCANNERS = {"movies": "Plex Movie", "shows": "Plex TV Series"}
TYPES = {"movies": "movie", "shows": "show"}


def _write(files: Files, container: str, path: str, text: str) -> None:
    """Plex's file stays with its owner, and out of reach of anyone else."""
    uid, gid = files.owner(container, path) or (0, 0)
    files.write(container, path, text, uid=uid, gid=gid, mode=0o600)


def claim_server(
    files: Files, http: Http, token: SecretStr, *, container: str, path: str, force: bool = False
) -> bool:
    """Link the server to the account of `token`. With `force`, replace an existing link."""
    text = files.read(container, path)
    if text is None:
        raise EffectFailed("Preferences.xml not found - wait for Plex to initialize")
    current = Preferences(text=SecretStr(text))
    if current.online_token and not force:
        return False
    if not current.machine_id:
        raise EffectFailed("ProcessedMachineIdentifier not found - wait for Plex to initialize")
    online = _exchange(http, token, current.machine_id)
    _write(files, container, path, preferences.inject_online_token(text, online))
    logger.info("Server claimed")
    return True


def _exchange(http: Http, claim: SecretStr, machine_id: str) -> str:
    try:
        response = http.request(
            "POST",
            f"{CLAIM_API}?{urlencode({'token': claim.get_secret_value()})}",
            headers={
                "X-Plex-Client-Identifier": machine_id,
                "X-Plex-Product": "Plex Media Server",
                "X-Plex-Version": "1.1",
            },
            timeout=30,
        )
    except PortError as e:
        raise EffectFailed(f"Failed to reach plex.tv: {e}") from None
    found = re.search(r"<authentication-token>([^<]+)</authentication-token>", response.body)
    if response.status >= 400 or not found:
        raise EffectFailed("Failed to exchange claim token - token may be expired or invalid")
    return found.group(1)


def claim(effect: ClaimServer, files: Files, http: Http) -> bool:
    return claim_server(files, http, effect.token, container=effect.container, path=effect.path)


def internal_url(effect: InternalUrl, files: Files) -> bool:
    text = files.read(effect.container, effect.path)
    if text is None:
        return False
    existing = Preferences(text=SecretStr(text)).connections
    if effect.url in existing:
        return False
    _write(
        files,
        effect.container,
        effect.path,
        preferences.add_connection(text, existing, effect.url),
    )
    logger.info("Added the internal URL to Plex's connections")
    return True


def create_library(effect: CreateLibrary, http: Http) -> bool:
    current = Sections.parse(effect.api.call(http, "GET", "/library/sections"))
    if effect.path in current.paths:
        return False
    query = urlencode(
        {
            "name": effect.name,
            "type": TYPES[effect.kind],
            "agent": AGENTS[effect.kind],
            "scanner": SCANNERS[effect.kind],
            "language": "en-US",
            "location": effect.path,
        },
        quote_via=quote_plus,
    )
    effect.api.call(http, "POST", f"/library/sections?{query}")
    logger.info("Created library %s", effect.name)
    return True
