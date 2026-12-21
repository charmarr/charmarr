# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Desired
from arrna.effects import Metrics, MetricSample, ReadyCheck, RunService
from arrna.ports import Http
from genes.arr_app.facts import ArrApi
from genes.arr_exporter.facts import Queue, QueueItem

COMMAND = "python -um scraparr.scraparr"


def exporter(container: str, prefix: str, app_port: int, port: int, api: ArrApi) -> Desired:
    return Desired.of(
        RunService(
            container=container,
            name=container,
            command=COMMAND,
            environment={
                f"{prefix}_URL": f"http://localhost:{app_port}",
                f"{prefix}_API_KEY": api.key,
                f"{prefix}_DETAILED": "true",
            },
        ),
        ReadyCheck(
            container=container,
            name=f"{container}-ready",
            url=f"http://localhost:{port}/metrics",
        ),
    )


def queue(api: ArrApi, http: Http) -> Queue:
    records = (api.call(http, "GET", "/queue") or {}).get("records", [])
    return Queue(items=tuple(QueueItem.model_validate(record) for record in records))


def queue_gauges(queue: Queue) -> Desired:
    """One series per queued item, so dashboards can show what is downloading."""
    if not queue.items:
        return Desired()

    def samples(field: str) -> tuple[MetricSample, ...]:
        return tuple(
            MetricSample(
                value=getattr(item, field),
                labels={"title": item.title, "status": item.status, "protocol": item.protocol},
            )
            for item in queue.items
        )

    return Desired.of(
        Metrics(
            name="charmarr_queue_item_size_bytes",
            help="Total size in bytes of a currently queued media item.",
            samples=samples("size"),
        ),
        Metrics(
            name="charmarr_queue_item_remaining_bytes",
            help="Bytes remaining to download for a currently queued media item.",
            samples=samples("sizeleft"),
        ),
    )
