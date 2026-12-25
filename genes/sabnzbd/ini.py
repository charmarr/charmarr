# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Edits the `[misc]` keys of sabnzbd.ini that the charm owns and leaves the rest as it is.

The file also holds the user's Usenet servers, categories and every other setting, and SABnzbd
writes it too. So lines are changed one by one, and a key that already has the wanted value is
not touched, however it is written.
"""

import re
from collections.abc import Mapping

SECTION = "misc"
_HEADER = re.compile(r"^\s*\[(?P<name>[^\[\]]+)\]\s*(#.*)?$")
_ANY_HEADER = re.compile(r"^\s*\[")
_KEY = re.compile(r"^(?P<indent>\s*)(?P<key>\w+)\s*=\s*(?P<value>.*?)\s*$")


def normal(value: str) -> tuple[str, ...]:
    """What a value means: SABnzbd writes lists as `a, b,`, and may quote."""
    items = (item.strip().strip("\"'").strip() for item in value.split(","))
    return tuple(item for item in items if item)


def edit(content: str | None, wanted: Mapping[str, str | None]) -> str:
    """Return the content with these `[misc]` keys. A value of None removes the key."""
    for key, value in wanted.items():
        if value is not None and any(c in value for c in "\r\n"):
            raise ValueError(f"{key}: a value must be on one line")
    lines = (content or "").splitlines()
    changed = False
    start = next(
        (i for i, line in enumerate(lines) if (m := _HEADER.match(line)) and m["name"] == SECTION),
        None,
    )
    if start is None:
        lines += ["", f"[{SECTION}]"] if lines else [f"[{SECTION}]"]
        start, changed = len(lines) - 1, True
    end = next(
        (i for i in range(start + 1, len(lines)) if _ANY_HEADER.match(lines[i])), len(lines)
    )

    for key, value in wanted.items():
        at = next(
            (i for i in range(start + 1, end) if (m := _KEY.match(lines[i])) and m["key"] == key),
            None,
        )
        if at is None and value is not None:
            insert = end
            while insert > start + 1 and not lines[insert - 1].strip():
                insert -= 1
            lines.insert(insert, f"{key} = {value}")
            end, changed = end + 1, True
        elif at is not None and value is None:
            del lines[at]
            end, changed = end - 1, True
        elif at is not None and value is not None:
            current = _KEY.match(lines[at])
            assert current
            if normal(current["value"]) != normal(value):
                lines[at] = f"{current['indent']}{key} = {value}"
                changed = True
    return "\n".join(lines) + "\n" if changed or content is None else content
