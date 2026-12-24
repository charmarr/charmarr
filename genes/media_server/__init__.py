# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Plex and Jellyfin share.

- `LIBRARIES` derives `Libraries` from the related media managers' root folders. The
  server's own gene creates them through its API, and never twice for one folder.
- `transcoding` mounts the node's GPU when the `hardware-transcoding` option is on.
- `offer` publishes how request managers reach the server, on `media-server`.
"""

from arrna import Desired, Gene, Need
from genes.media_manager.facts import MediaManagerData
from genes.media_server import decide
from genes.media_server.decide import MANAGERS, offer
from genes.media_server.facts import Libraries, Library, TranscodingSettings

__all__ = ["LIBRARIES", "Libraries", "Library", "offer", "transcoding"]

LIBRARIES = Gene(
    name="media_libraries",
    needs=(Need(endpoint=MANAGERS, model=MediaManagerData),),
    derive=decide.libraries,
)


def transcoding(*, containers: tuple[str, ...]) -> Gene:
    def run(settings: TranscodingSettings) -> Desired:
        return decide.transcoding(containers, settings)

    return Gene(name="hardware_transcoding", decide=run)
