# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Reading and patching Jellyfin's system.xml."""

import re

_METRICS = re.compile(r"<EnableMetrics>\s*(true|false)\s*</EnableMetrics>", re.IGNORECASE)
_ROOT = re.compile(r"(<ServerConfiguration\b[^>]*>)")


def metrics_enabled(content: str | None) -> bool:
    found = _METRICS.search(content or "")
    return found is not None and found.group(1).lower() == "true"


def enable_metrics(content: str) -> str:
    """Jellyfin seeds `<EnableMetrics>false</EnableMetrics>`. Flip it, or add it if absent."""
    if _METRICS.search(content):
        return _METRICS.sub("<EnableMetrics>true</EnableMetrics>", content)
    return _ROOT.sub(
        lambda root: f"{root.group(1)}\n  <EnableMetrics>true</EnableMetrics>", content, count=1
    )
