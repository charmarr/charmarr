# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re


def inject_online_token(text: str, token: str) -> str:
    if "PlexOnlineToken" in text:
        return re.sub(r'PlexOnlineToken="[^"]*"', f'PlexOnlineToken="{token}"', text)
    return text.replace("/>", f' PlexOnlineToken="{token}"/>')


def add_connection(text: str, existing: tuple[str, ...], url: str) -> str:
    joined = ",".join([*existing, url])
    if "customConnections=" in text:
        return re.sub(r'customConnections="[^"]*"', f'customConnections="{joined}"', text)
    return text.replace("/>", f' customConnections="{joined}"/>')
