# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Secrets this charm owns, by label."""

import logging
from collections.abc import Mapping

import ops

from arrna.contract import Credential

logger = logging.getLogger(__name__)

POLICIES = {
    "disabled": ops.SecretRotate.NEVER,
    "daily": ops.SecretRotate.DAILY,
    "monthly": ops.SecretRotate.MONTHLY,
    "yearly": ops.SecretRotate.YEARLY,
}


class JujuSecrets:
    """Reads each secret once per hook, and remembers what this hook wrote.

    Juju only saves a new value when the hook succeeds, so it must not be read back.
    """

    def __init__(self, charm: ops.CharmBase, credentials: tuple[Credential, ...]) -> None:
        self._charm = charm
        self._credentials = {c.label: c for c in credentials}
        self._content: dict[str, Mapping[str, str] | None] = {}
        self._ids: dict[str, str] = {}
        self.written: set[str] = set()

    def read(self, label: str) -> Mapping[str, str] | None:
        if label not in self._content:
            self._content[label] = self._fetch(label)
        return self._content[label]

    def write(self, label: str, content: Mapping[str, str]) -> None:
        if self.read(label) is None:
            secret = self._charm.app.add_secret(
                dict(content),
                label=label,
                description=f"{self._charm.app.name} {label}",
                rotate=self._policy(label),
            )
            if secret.id:
                self._ids[label] = secret.id
        else:
            self._charm.model.get_secret(label=label).set_content(dict(content))
        self._content[label] = dict(content)
        self.written.add(label)

    def id(self, label: str) -> str:
        if label not in self._ids:
            self._ids[label] = self._info(label).id
        return self._ids[label]

    def grant(self, label: str, relation: ops.Relation) -> None:
        self._charm.model.get_secret(id=self.id(label)).grant(relation)

    def sync_policies(self) -> None:
        """Make the rotation policies follow the config, also back to disabled."""
        for label, credential in self._credentials.items():
            if credential.rotation is None or label in self.written or not self.read(label):
                continue
            info = self._info(label)
            self._ids[label] = info.id
            wanted = self._policy(label)
            if (info.rotation or ops.SecretRotate.NEVER) != wanted:
                self._charm.model.get_secret(label=label).set_info(rotate=wanted)
                logger.info("Rotation of %s is now %s", label, wanted.value)

    def _fetch(self, label: str) -> Mapping[str, str] | None:
        # Any other error must fail the hook. Treating it as "missing" would replace the secret.
        try:
            return _latest(self._charm.model, label=label)
        except ops.SecretNotFoundError:
            return None

    def _info(self, label: str) -> ops.SecretInfo:
        # Not through get_secret, which reads the content as well.
        backend = self._charm.model._backend  # pyright: ignore[reportPrivateUsage]
        return backend.secret_info_get(label=label)

    def _policy(self, label: str) -> ops.SecretRotate:
        option = self._credentials[label].rotation
        value = str(self._charm.config.get(option, "disabled")) if option else "disabled"
        return POLICIES.get(value.lower(), ops.SecretRotate.NEVER)


def read_shared(model: ops.Model, secret_id: str) -> Mapping[str, str] | None:
    """Read a secret someone shared with us. None if it is gone or not granted."""
    try:
        return _latest(model, id=secret_id)
    except (ops.SecretNotFoundError, ops.ModelError):
        return None


def _latest(
    model: ops.Model, *, id: str | None = None, label: str | None = None
) -> Mapping[str, str]:
    """Read a secret with one question to Juju. Each takes about 20 ms.

    `get_secret(...).get_content(refresh=True)` asks twice.
    """
    backend = model._backend  # pyright: ignore[reportPrivateUsage]
    return backend.secret_get(id=id, label=label, refresh=True)
