# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import hashlib
import json
from collections.abc import Mapping, Sequence, Set
from typing import Any

from pydantic import BaseModel, SecretStr


def fingerprint(value: Any) -> str:
    """Return a stable hash. Secrets count with their real value."""
    return hashlib.sha256(json.dumps(_plain(value), sort_keys=True).encode()).hexdigest()


def _plain(value: Any) -> Any:
    match value:
        case SecretStr():
            return value.get_secret_value()
        case BaseModel():
            return {name: _plain(getattr(value, name)) for name in type(value).model_fields}
        case Mapping():
            return {str(k): _plain(v) for k, v in value.items()}
        case str() | int() | float() | bool() | None:
            return value
        case Set():
            return sorted((_plain(v) for v in value), key=repr)
        case Sequence():
            return [_plain(v) for v in value]
    raise TypeError(f"Cannot fingerprint a {type(value).__name__}")
