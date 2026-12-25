# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""qBittorrent.conf: the WebUI settings the charm owns, and the password hash in it.

qBittorrent 5.3 keeps them as `[WebUI]` `Password_PBKDF2=`. Before it, they were
`[Preferences]` `WebUI\\Password_PBKDF2=`; such keys are read too, and dropped when the charm
writes, so a stale copy never decides anything. The password is `@ByteArray(SALT:HASH)`:
PBKDF2-SHA512 with 100000 iterations over a random salt, both in base64. qBittorrent may quote
the value when it writes the file itself.
"""

import base64
import hashlib
import hmac
import re
import secrets

ITERATIONS = 100000
SALT_BYTES = 16
SECTION = "WebUI"
USERNAME = "Username"
PASSWORD = "Password_PBKDF2"
_OLD_SECTION = "Preferences"
_OLD_PREFIX = "WebUI\\"

# Localhost needs no login, for the charm's own calls and the health checks. The others are
# off because the WebUI is reached by name from other apps.
OPEN_SETTINGS = {
    "LocalHostAuth": "false",
    "CSRFProtection": "false",
    "HostHeaderValidation": "false",
}

_HEADER = re.compile(r"^\[(?P<name>[^\]]+)\]\s*$")
_STORED = re.compile(r"^\"?@ByteArray\(([A-Za-z0-9+/=]+):([A-Za-z0-9+/=]+)\)\"?$")


def generate_hash(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    return f"@ByteArray({base64.b64encode(salt).decode()}:{_digest(password, salt)})"


def _digest(password: str, salt: bytes) -> str:
    raw = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, ITERATIONS)
    return base64.b64encode(raw).decode()


def stored_hash(content: str | None) -> str | None:
    """The password hash in the file, where qBittorrent 5.3 keeps it or where it was before."""
    lines = (content or "").splitlines()
    found = _value(lines, SECTION, PASSWORD)
    return found if found is not None else _value(lines, _OLD_SECTION, _OLD_PREFIX + PASSWORD)


def password_matches(content: str | None, password: str) -> bool:
    """Whether the hash qBittorrent uses is the hash of `password`."""
    return matching_hash(content, password) is not None


def matching_hash(content: str | None, password: str) -> str | None:
    """The hash qBittorrent uses, if it is the hash of `password`."""
    stored = stored_hash(content)
    found = _STORED.match(stored or "")
    if found is None:
        return None
    try:
        salt = base64.b64decode(found.group(1), validate=True)
    except ValueError:
        return None
    return stored if hmac.compare_digest(_digest(password, salt), found.group(2)) else None


def edit(content: str | None, values: dict[str, str]) -> str:
    """Set each key in `[WebUI]` and drop its old copy. Everything else in the file stays."""
    lines = (content or "").splitlines()
    old = {_OLD_PREFIX + key for key in values}
    lines = [
        line
        for at, line in enumerate(lines)
        if not (_section(lines, at) == _OLD_SECTION and line.split("=", 1)[0] in old)
    ]
    for key, value in values.items():
        line = f"{key}={value}"
        at = _find(lines, SECTION, key)
        if at is not None:
            lines[at] = line
            continue
        header = next((i for i, x in enumerate(lines) if _name(x) == SECTION), None)
        if header is None:
            lines = [f"[{SECTION}]", line, *lines]
        else:
            lines.insert(header + 1, line)
    return "\n".join(lines) + "\n"


def _name(line: str) -> str | None:
    found = _HEADER.match(line.strip())
    return found["name"] if found else None


def _section(lines: list[str], at: int) -> str | None:
    return next((n for line in reversed(lines[:at]) if (n := _name(line))), None)


def _find(lines: list[str], section: str, key: str) -> int | None:
    return next(
        (
            at
            for at, line in enumerate(lines)
            if line.split("=", 1)[0] == key and _section(lines, at) == section
        ),
        None,
    )


def _value(lines: list[str], section: str, key: str) -> str | None:
    at = _find(lines, section, key)
    return None if at is None else lines[at].split("=", 1)[1].strip()
