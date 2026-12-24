# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The SLO catalogue, handed to sloth."""

import logging
from pathlib import Path
from typing import Any

from genes.crowsnest.facts import SloCatalog

ENDPOINT = "sloth"

logger = logging.getLogger(__name__)


class Slos:
    """Reads every `src/slos/*.yaml` of the charm. A new SLO is a new file, with no code."""

    def __init__(self, charm: Any) -> None:
        from charmlibs.interfaces.sloth import (  # pyright: ignore[reportMissingImports]
            SlothProvider,
        )

        self._provider = SlothProvider(charm, relation_name=ENDPOINT)
        self._folder = Path(charm.charm_dir) / "src" / "slos"

    def publish(self) -> SloCatalog:
        files = sorted(self._folder.glob("*.yaml"))
        if not files:
            logger.warning("No SLO files found in %s", self._folder)
            return SloCatalog()
        catalog = "\n---\n".join(file.read_text().strip() for file in files)
        try:
            self._provider.provide_slos(catalog)
        except Exception as e:
            logger.exception("Failed to publish the SLO catalogue")
            return SloCatalog(error=str(e))
        return SloCatalog()
