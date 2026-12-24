# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The Grafana datasource of the graph server, which follows the ingress."""

from typing import Any

ENDPOINT = "grafana-source"
INGRESS = "ingress"
TYPE = "hamedkarbasi93-nodegraphapi-datasource"


def ingress_url(charm: Any) -> str | None:
    import ops
    from charms.traefik_k8s.v2.ingress import (  # pyright: ignore[reportMissingImports]
        IngressError,
        IngressProviderAppData,
    )

    for relation in charm.model.relations[INGRESS]:
        if not relation.active or relation.app is None:
            continue
        try:
            databag = relation.data[relation.app]
            published = IngressProviderAppData.load(databag).ingress if databag else None
        except (ops.ModelError, IngressError):
            continue
        if published is not None:
            return str(published.url)
    return None


def datasource(charm: Any, *, port: int) -> Any:
    """Tells Grafana where the graph is: the ingress URL, else the Kubernetes service."""
    import ops
    from charms.grafana_k8s.v0.grafana_source import (  # pyright: ignore[reportMissingImports]
        GrafanaSourceProvider,
    )

    fallback = f"http://{charm.app.name}.{charm.model.name}.svc.cluster.local:{port}"

    class Datasource(ops.Object):
        def __init__(self) -> None:
            super().__init__(charm, "datasource")
            url = ingress_url(charm) or fallback
            # The plugin's proxy route is built from `jsonData.url`, and is empty without it.
            self._provider = GrafanaSourceProvider(
                charm,
                source_type=TYPE,
                source_url=url,
                extra_fields={"url": url},
                relation_name=ENDPOINT,
            )
            for event in (
                charm.on.update_status,
                charm.on.upgrade_charm,
                charm.on.leader_elected,
                charm.on[INGRESS].relation_changed,
                charm.on[INGRESS].relation_broken,
            ):
                self.framework.observe(event, self._update)

        def _update(self, _: ops.EventBase) -> None:
            url = ingress_url(charm) or fallback
            # The library only reads the jsonData URL when it is constructed.
            self._provider._extra_fields = {"url": url}
            self._provider.update_source(url)

    return Datasource()
