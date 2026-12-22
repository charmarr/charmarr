# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Pebble logs to Loki, charm traces to Tempo, and Velero backups of the app's claims."""

from typing import Any

from arrna import Gene, Offer

LOGGING = "logging"
TRACING = "charm-tracing"
BACKUP = "velero-backup-config"


def logging(charm: Any) -> Any:
    from charms.loki_k8s.v1.loki_push_api import (  # pyright: ignore[reportMissingImports]
        LogForwarder,
    )

    return LogForwarder(charm, relation_name=LOGGING)


def tracing(charm: Any) -> Any:
    import ops

    return ops.tracing.Tracing(  # pyright: ignore[reportAttributeAccessIssue]
        charm, tracing_relation_name=TRACING
    )


def backup(charm: Any) -> Any:
    from charms.velero_libs.v0.velero_backup_config import (  # pyright: ignore[reportMissingImports]
        VeleroBackupProvider,
        VeleroBackupSpec,
    )

    spec = VeleroBackupSpec(
        include_namespaces=[charm.model.name],
        include_resources=["persistentvolumeclaims"],
        label_selector={"app.kubernetes.io/name": charm.app.name},
        ttl="720h",
    )
    return VeleroBackupProvider(charm, relation_name=BACKUP, spec=spec)


def gene(*, backup_claims: bool = True) -> Gene:
    """Without `backup_claims`, for a charm whose app has no volumes of its own."""
    offers = (Offer(endpoint=LOGGING, create=logging), Offer(endpoint=TRACING, create=tracing))
    if backup_claims:
        offers += (Offer(endpoint=BACKUP, create=backup),)
    return Gene(name="platform", offers=offers)


GENE = gene()
