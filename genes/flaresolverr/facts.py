# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Fact, Settings

CONTAINER = "flaresolverr"
SERVICE = "flaresolverr"
PORT = 8191
METRICS_PORT = 8192
HEALTH = "/health"


class FlareSolverrSettings(Settings):
    log_level: str = "info"
    timeout: int = 60000
    """Browser navigation timeout in milliseconds."""


class Responding(Fact):
    """FlareSolverr answers its health check."""
