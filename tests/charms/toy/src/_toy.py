# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import secrets
from datetime import timedelta

from pydantic import BaseModel, Field, SecretStr

from arrna import (
    Absent,
    Action,
    Active,
    ConfigSecret,
    Credential,
    CredentialFact,
    Desired,
    Effect,
    Fact,
    Gene,
    Identity,
    Need,
    Once,
    Peers,
    Phase,
    Settings,
    Unknown,
)
from arrna.effects import (
    ContainerEffect,
    EnsureDir,
    EnsureOwner,
    EnsureUser,
    HttpProbe,
    KubeObject,
    Metrics,
    MetricSample,
    OpenPorts,
    PodPart,
    Publish,
    ReadyCheck,
    RunService,
    Watch,
    WriteFile,
)
from arrna.ports import Files, Http

PORT = 8080
URL = f"http://localhost:{PORT}"
UID = 1234


class ApiKey(CredentialFact):
    api_key: SecretStr


class WebSettings(Settings):
    greeting: str = Field("hello", max_length=20)
    volume_size: int = 1
    password: ConfigSecret | None = None


class WebReady(Fact):
    greeting: str


class ServerData(BaseModel):
    url: str
    api_key_secret_id: str


class Stamp(ContainerEffect):
    """Adds a line to a file, so a test can count how often it ran."""

    phase = Phase.API
    path: str


def stamp(effect: Stamp, files: Files) -> bool:
    lines = files.read(effect.container, effect.path) or ""
    files.write(effect.container, effect.path, f"{lines}x\n", uid=UID, gid=UID, mode=0o644)
    return True


def new_key() -> ApiKey:
    return ApiKey(api_key=SecretStr(secrets.token_hex(16)))


def web_ready(http: Http) -> WebReady | Unknown:
    response = http.request("GET", f"{URL}/index.html")
    if response.status != 200:
        return Unknown(reason="Waiting for the web server")
    return WebReady(greeting=response.body)


def web(key: ApiKey, settings: WebSettings) -> Desired:
    password = settings.password.content["password"] if settings.password else None
    return Desired.of(
        EnsureOwner(container="web", path="/config", uid=UID, gid=UID),
        EnsureUser(container="web", name="toy", uid=UID, gid=UID),
        EnsureDir(container="web", path="/config/www", uid=UID, gid=UID),
        _page("index.html", settings.greeting),
        WriteFile(
            container="web", path="/config/key", content=key.api_key, uid=UID, gid=UID, mode=0o600
        ),
        RunService(
            container="web",
            name="web",
            command=f"httpd -f -p {PORT} -h /config/www",
            environment={"PASSWORD": password} if password else {},
            uid=UID,
            gid=UID,
            restart_on=(key.api_key,),
        ),
        Watch(container="web", name="web", probe=HttpProbe(port=PORT, path="/index.html")),
        OpenPorts(ports=(PORT,)),
    )


def _page(name: str, content: str) -> Effect:
    return WriteFile(
        container="web", path=f"/config/www/{name}", content=content, uid=UID, gid=UID
    )


def readiness() -> Desired:
    return Desired.of(ReadyCheck(container="web", name="web-ready", url=f"{URL}/index.html"))


def pod(settings: WebSettings) -> Desired:
    limit = {"emptyDir": {"sizeLimit": f"{settings.volume_size}M"}}
    return Desired.of(
        PodPart(kind="volume", name="scratch", value=limit),
        PodPart(kind="mount", target="web", name="/scratch", value={"name": "scratch"}),
    )


def _note(me: Identity) -> KubeObject:
    metadata = {"name": f"{me.app}-note", "namespace": me.model}
    return KubeObject(
        manifest={
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": metadata,
            "data": {"app": me.app},
        }
    )


def note(me: Identity) -> Desired:
    return Desired.of(_note(me))


def remove_note(me: Identity) -> Desired:
    return Desired.of(Absent(effect=_note(me))) if me.planned_units == 0 else Desired()


def after_start(ready: WebReady) -> Desired:
    once = Once(
        name="stamp",
        effect=Stamp(container="web", path="/config/www/stamps"),
        inputs=(),
        max_age=timedelta(days=1),
    )
    return Desired.of(once, status=Active(message=f"Serving {ready.greeting}"))


def server(me: Identity, key: ApiKey, ready: WebReady) -> Desired:
    return Desired.of(
        Publish(
            endpoint="server",
            model=ServerData,
            values={"url": f"http://{me.service_host}:{PORT}"},
            secrets={"api_key_secret_id": "api-key"},
        )
    )


def backends(peers: Peers[ServerData]) -> Desired:
    lines = [
        f"{p.app} {p.data.url} {len(p.secrets['api_key_secret_id']['api-key'].get_secret_value())}"
        for p in peers.ready
    ]
    count = MetricSample(value=len(peers.ready))
    return Desired.of(
        _page("backends", "\n".join(lines)),
        Metrics(name="toy_backends", help="Related backends", samples=(count,)),
    )


RECIPE = (
    Gene(
        name="web",
        credentials=(
            Credential(label="api-key", fact=ApiKey, create=new_key, rotation="api-key-rotation"),
        ),
        observe=web_ready,
        decide=(web, pod, after_start),
        handlers={Stamp: stamp},
        actions=(
            Action(name="rotate-api-key", rotates="api-key"),
            Action(name="stamp", reruns="stamp"),
        ),
        containers=("web",),
        storages=("config",),
    ),
    Gene(name="readiness", decide=readiness, every_unit=True),
    Gene(name="note", decide=note, teardown=remove_note),
    Gene(name="server", decide=server, endpoints=("server",)),
    Gene(
        name="backends",
        needs=(Need(endpoint="backend", model=ServerData, secrets=("api_key_secret_id",)),),
        decide=backends,
    ),
)
