# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna import CredentialFact, Fact, Settings

CONTAINER = "jellyfin"
SERVICE = "jellyfin"
PORT = 8096
CONFIG = "/config"
DATA = f"{CONFIG}/data"
CACHE = f"{CONFIG}/cache"
LOG = f"{CONFIG}/log"
SYSTEM_XML = f"{CONFIG}/system.xml"
WEB = "/usr/share/jellyfin/web"
BINARY = "/usr/bin/jellyfin"
FFMPEG = "/usr/lib/jellyfin-ffmpeg/ffmpeg"
URL = f"http://localhost:{PORT}"

ADMIN = "admin-credentials"
ADMIN_USERNAME = "charmarr"
ADMIN_PASSWORD_BYTES = 24
API_KEY = "api-key"
API_KEY_APP = "charmarr"


class JellyfinSettings(Settings):
    timezone: str = "Etc/UTC"


class AdminCredentials(CredentialFact):
    """The administrator the charm creates in the startup wizard."""

    username: SecretStr
    password: SecretStr


class ApiKey(CredentialFact):
    """A server-wide key Jellyfin made for the charm. It survives password changes."""

    api_key: SecretStr


class Wizard(Fact):
    """Whether the startup wizard has run, by the charm or by a person."""

    completed: bool


class MetricsEnabled(Fact):
    """Whether system.xml turns on Jellyfin's native Prometheus endpoint."""

    enabled: bool


class JellyfinApi(Fact):
    """Jellyfin answers, and the key to call it with."""

    url: str
    key: SecretStr
