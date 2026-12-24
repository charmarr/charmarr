# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""qBittorrent.conf: the WebUI settings the charm owns, and the password hash in it.

The password is stored as `@ByteArray(SALT:HASH)`: PBKDF2-SHA512 with 100000 iterations over a
random salt, both in base64. qBittorrent may quote the value when it writes the file itself.
"""

import base64
import hashlib
import hmac
import re
import secrets

ITERATIONS = 100000
SALT_BYTES = 16
SECTION = "Preferences"
USERNAME = "WebUI\\Username"
PASSWORD = "WebUI\\Password_PBKDF2"

# Localhost needs no login, for the charm's own calls and the health checks. The others are
# off because the WebUI is reached by name from other apps.
OPEN_SETTINGS = {
    "WebUI\\LocalHostAuth": "false",
    "WebUI\\CSRFProtection": "false",
    "WebUI\\HostHeaderValidation": "false",
}

_HASH = re.compile(
    rf"^{re.escape(PASSWORD)}=\"?@ByteArray\(([A-Za-z0-9+/=]+):([A-Za-z0-9+/=]+)\)\"?\s*$",
    re.MULTILINE,
)


def generate_hash(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    return f"@ByteArray({base64.b64encode(salt).decode()}:{_digest(password, salt)})"


def _digest(password: str, salt: bytes) -> str:
    raw = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, ITERATIONS)
    return base64.b64encode(raw).decode()


def password_matches(content: str | None, password: str) -> bool:
    """Whether the hash stored in the file is the hash of `password`."""
    found = _HASH.search(content or "")
    if found is None:
        return False
    try:
        salt = base64.b64decode(found.group(1), validate=True)
    except ValueError:
        return False
    return hmac.compare_digest(_digest(password, salt), found.group(2))


def edit(content: str | None, values: dict[str, str]) -> str:
    """Set each key in the `[Preferences]` section. Everything else in the file stays."""
    text = content or ""
    for key, value in values.items():
        pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
        line = f"{key}={value}"
        if pattern.search(text):
            text = pattern.sub(lambda _, line=line: line, text, count=1)
        elif f"[{SECTION}]" in text:
            text = text.replace(f"[{SECTION}]", f"[{SECTION}]\n{line}", 1)
        else:
            text = f"[{SECTION}]\n{line}\n" + text
    return text
