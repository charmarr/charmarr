# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from collections.abc import Callable, Iterable, Mapping

from pydantic import BaseModel, SecretStr, ValidationError

from arrna.contract import Blocked, Need, Peer, Peers

logger = logging.getLogger(__name__)

type ReadSecret = Callable[[str], Mapping[str, str] | None]


def gather_peers(
    need: Need, published: Iterable[tuple[str, str | None]], read_secret: ReadSecret
) -> Peers[BaseModel] | Blocked:
    """Turn the JSON published on each relation, given with the app's name, into peers.

    An app with missing or invalid data, or a secret we cannot read, is never
    dropped silently: it sets `pending`, so that nobody prunes it.
    """
    published = sorted(published, key=lambda item: item[0])
    if need.required and not published:
        return Blocked(reason=f"Waiting for {need.endpoint} relation")
    ready: list[Peer[BaseModel]] = []
    for app, text in published:
        peer = _peer(need, app, text, read_secret)
        if peer is not None:
            ready.append(peer)
    model = need.model
    return Peers[model](ready=tuple(ready), pending=len(ready) < len(published))


def _peer(need: Need, app: str, text: str | None, read_secret: ReadSecret) -> Peer | None:
    if not text:
        return None
    try:
        data = need.model.model_validate_json(text)
    except ValidationError as e:
        fields = ", ".join(".".join(map(str, error["loc"])) for error in e.errors())
        logger.warning("Ignoring invalid data from %s on %s: %s", app, need.endpoint, fields)
        return None
    secrets: dict[str, dict[str, SecretStr]] = {}
    for field in need.secrets:
        secret_id = getattr(data, field)
        if secret_id is None:
            continue
        content = read_secret(secret_id)
        if content is None:
            logger.info("Cannot read %s of %s yet", field, app)
            return None
        secrets[field] = {name: SecretStr(value) for name, value in content.items()}
    model = need.model
    return Peer[model](app=app, data=data, secrets=secrets)
