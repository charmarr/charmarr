# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re

from arrna.ports import Files
from genes.arr_app.effects import ConfigXml

EMPTY = '<?xml version="1.0" encoding="utf-8"?>\n<Config>\n</Config>\n'


def config_xml(effect: ConfigXml, files: Files) -> bool:
    current = files.read(effect.container, effect.path)
    wanted = edit_config(
        current or EMPTY,
        {
            "ApiKey": effect.api_key.get_secret_value(),
            "UrlBase": effect.url_base,
            "Port": str(effect.port),
            "BindAddress": effect.bind_address,
            "LogLevel": effect.log_level,
        },
    )
    if wanted == current:
        return False
    files.write(effect.container, effect.path, wanted, uid=effect.uid, gid=effect.gid, mode=0o644)
    return True


def edit_config(content: str, elements: dict[str, str | None]) -> str:
    """Set each element, or remove it when the value is None."""
    for element, value in elements.items():
        pattern = rf"<{element}>[^<]*</{element}>"
        if value is None:
            content = re.sub(rf"\s*{pattern}", "", content)
        elif re.search(pattern, content):
            content = re.sub(pattern, f"<{element}>{value}</{element}>", content)
        else:
            content = content.replace("</Config>", f"  <{element}>{value}</{element}>\n</Config>")
    return content
