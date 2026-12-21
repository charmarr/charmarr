# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A small made-up app, used by the engine tests. A counter with an API and a key."""

from pydantic import BaseModel, SecretStr

from arrna import (
    Active,
    Credential,
    CredentialFact,
    Desired,
    Effect,
    Fact,
    Gene,
    Need,
    Peers,
    Phase,
    Previous,
    Settings,
    Unknown,
)
from arrna.effects import OpenPorts, Publish, RunService, WriteFile
from arrna.ports import Http


class Key(CredentialFact):
    api_key: SecretStr


class AppSettings(Settings):
    greeting: str = "hello"


class ApiReady(Fact):
    version: str


class ServerData(BaseModel):
    url: str
    key_id: str


class SetGreeting(Effect):
    phase = Phase.API
    text: str


def create_key(previous: Previous[Key]) -> Key:
    old = previous.value.api_key.get_secret_value() if previous.value else "key-0"
    return Key(api_key=SecretStr(f"key-{int(old.split('-')[1]) + 1}"))


def api_ready(key: Key, http: Http) -> ApiReady | Unknown:
    response = http.request("GET", "http://app/version")
    if response.status != 200:
        return Unknown(reason="Waiting for the app")
    return ApiReady(version=response.body)


def run_app(key: Key, settings: AppSettings) -> Desired:
    return Desired.of(
        WriteFile(container="app", path="/etc/key", content=key.api_key, uid=1, gid=1),
        RunService(container="app", name="app", command="/app", restart_on=(key.api_key,)),
        OpenPorts(ports=(80,)),
    )


def greet(settings: AppSettings, ready: ApiReady) -> Desired:
    return Desired.of(SetGreeting(text=settings.greeting), status=Active(message=ready.version))


def set_greeting(effect: SetGreeting, http: Http) -> bool:
    if http.request("GET", "http://app/greeting").body == effect.text:
        return False
    http.request("POST", "http://app/greeting", json=effect.text)
    return True


def publish(key: Key) -> Desired:
    return Desired.of(
        Publish(
            endpoint="server",
            model=ServerData,
            values={"url": "http://app"},
            secrets={"key_id": "api-key"},
        )
    )


APP = Gene(
    name="app",
    credentials=(Credential(label="api-key", fact=Key, create=create_key),),
    observe=api_ready,
    decide=(run_app, greet, publish),
    handlers={SetGreeting: set_greeting},
)


class ClientFile(Effect):
    phase = Phase.API
    lines: tuple[str, ...]
    prune: bool


def use_servers(servers: Peers[ServerData]) -> Desired:
    lines = tuple(
        f"{p.app}={p.secrets['key_id']['api-key'].get_secret_value()}" for p in servers.ready
    )
    return Desired.of(ClientFile(lines=lines, prune=not servers.pending))


def write_client_file(effect: ClientFile, http: Http) -> bool:
    if http.request("GET", "http://client").body == str(effect.lines):
        return False
    http.request("PUT", "http://client", json=str(effect.lines))
    return True


CLIENT = Gene(
    name="client",
    needs=(Need(endpoint="server", model=ServerData, secrets=("key_id",)),),
    decide=use_servers,
    handlers={ClientFile: write_client_file},
)
