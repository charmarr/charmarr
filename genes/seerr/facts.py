# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from pydantic import BaseModel, SecretStr

from arrna import CredentialFact, Fact, Settings

CONTAINER = "seerr"
SERVICE = "seerr"
PORT = 5055
CONFIG = "/app/config"
SETTINGS_JSON = f"{CONFIG}/settings.json"
URL = f"http://localhost:{PORT}"
# The image ships this user, which is the one that can write to the config volume.
UID = 1000
GID = 1000

API_KEY = "api-key"

Manager = Literal["radarr", "sonarr"]


class SeerrSettings(Settings):
    log_level: Literal["debug", "info", "warn", "error"] = "info"


class ApiKey(CredentialFact):
    """The key Seerr's settings.json holds. Seerr made the first one, and Juju owns it since."""

    api_key: SecretStr


class Setup(Fact):
    """Whether first-run setup is done, and the media server Seerr was set up against."""

    initialized: bool
    server: str | None = None
    """None until setup picked a media server."""
    jellyfin_id: str | None = None
    """The Id of the Jellyfin that Seerr was set up against."""


class SeerrApi(Fact):
    """Seerr answers, and the key to call it with."""

    url: str
    key: SecretStr


class RelatedJellyfin(Fact):
    """The related Jellyfin's Id. None when there is none to compare, or it does not answer."""

    server_id: str | None = None


class ServerMatch(Fact):
    """Seerr is not set up against another media server than the one related."""


class RequestCounts(Fact):
    """Seerr's requests by status. Empty when it cannot say."""

    counts: tuple[tuple[str, float], ...] = ()


class MediaManagerRequest(BaseModel):
    """What a request manager publishes to the media managers. Fields as in charmarr-lib."""

    requester: Literal["seerr"] = "seerr"
    instance_name: str


class ManagerServer(BaseModel, frozen=True):
    """A Radarr or Sonarr as Seerr should know it."""

    name: str
    hostname: str
    port: int
    api_key: SecretStr
    use_ssl: bool
    is_4k: bool
    is_anime: bool
    directory: str
    profile_id: int | None
    profile_name: str
    base_path: str | None
