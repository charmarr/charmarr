# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Commands into the model for Plex's tests, and how to build what they deploy."""

import functools
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import jubilant
import yaml

CHARM_DIR = Path(__file__).resolve().parents[2]
ROOT = CHARM_DIR.parents[1]
PLEX = "plex"
STORAGE = "charmarr-storage"


def settle(juju: jubilant.Juju) -> None:
    """Storage active, Plex waiting for a claim token, all quiet. On failure, what the agents logged."""

    def ready(status: jubilant.Status) -> bool:
        unit = status.apps[PLEX].units.get(f"{PLEX}/0")
        waiting = unit is not None and unit.workload_status.current == "waiting"
        return (
            waiting
            and unit is not None
            and "claim-token" in unit.workload_status.message
            and status.apps[STORAGE].is_active
            and jubilant.all_agents_idle(status)
        )

    try:
        juju.wait(ready, error=jubilant.any_error, timeout=900, delay=3, successes=3)
    except jubilant.WaitError:
        print(juju.cli("debug-log", "--replay", "--no-tail", "--level", "WARNING"), flush=True)
        raise


def ensure_model(juju: jubilant.Juju) -> None:
    """pytest-jubilant hides add-model's errors, so the model may be missing. Make it, or fail."""
    try:
        juju.cli("show-model", juju.model or "", include_model=False)
    except jubilant.CLIError:
        print(f"Model {juju.model} is missing, making it again", flush=True)
        juju.add_model(juju.model or "")


def deploy_storage(juju: jubilant.Juju) -> None:
    juju.deploy(
        "charmarr-storage-k8s",
        app=STORAGE,
        channel=os.environ.get("CHARMARR_STORAGE_CHANNEL", "latest/edge"),
        trust=True,
        config={
            "backend-type": "storage-class",
            "storage-class": "csi-rawfile-default",
            # csi-rawfile-default is ReadWriteOnce only. The charm defaults to ReadWriteMany.
            "access-mode": "ReadWriteOnce",
            "size": "1Gi",
            "puid": "1000",
            "pgid": "1000",
        },
    )


def get(juju: jubilant.Juju, url: str) -> tuple[int, str]:
    """The status code and body of a GET from inside Plex's pod."""
    # juju exec runs it in a shell, where a URL's `&` would end the command.
    done = juju.exec(
        "curl", "-s", "--max-time", "10", "-w", r"\n%{http_code}", shlex.quote(url),
        unit=f"{PLEX}/0",
    )  # fmt: skip
    body, code = done.stdout.rsplit("\n", 1)
    return int(code), body


def volumes(juju: jubilant.Juju) -> list[str]:
    """The names of the volumes in Plex's pod template."""
    done = subprocess.run(
        [
            "kubectl", "-n", juju.model or "", "get", "statefulset", PLEX,
            "-o", "jsonpath={.spec.template.spec.volumes[*].name}",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )  # fmt: skip
    return done.stdout.split()


def ingress_url(juju: jubilant.Juju, unit: str) -> str:
    """The URL the ingress gave the unit, once Traefik routes it.

    Traefik gives the URL only once it has an address of its own, and refuses or answers 503
    for a few seconds after, until it has loaded the route.
    """
    for _ in range(100):
        try:
            url = relation_data(juju, unit, "ingress", "ingress")["url"].rstrip("/")
            break
        except AssertionError:
            time.sleep(3)
    else:
        url = relation_data(juju, unit, "ingress", "ingress")["url"].rstrip("/")
    code = "none"
    for _ in range(30):
        try:
            done = juju.exec(
                "curl", "-s", "-o", "/dev/null", "--max-time", "10", "-w", "%{http_code}",
                shlex.quote(url), unit=unit,
            )  # fmt: skip
        except jubilant.TaskError:
            # Traefik may refuse connections for a moment after it gets its address.
            code = "refused"
            time.sleep(2)
            continue
        code = done.stdout.strip()
        if code != "503":
            break
        time.sleep(2)
    else:
        raise AssertionError(f"Traefik never routed {url}, last answer: {code}")
    return url


def relation_data(juju: jubilant.Juju, unit: str, endpoint: str, key: str) -> dict[str, Any]:
    """What the other side of a relation published, as the unit sees it."""
    shown = json.loads(juju.cli("show-unit", unit, "--format=json"))
    for relation in shown[unit].get("relation-info", []):
        if relation.get("endpoint") == endpoint and key in relation.get("application-data", {}):
            return json.loads(relation["application-data"][key])
    raise AssertionError(f"{unit} sees no {key} on {endpoint}")


def packed(charm: Path) -> Path:
    """The charm CI built, or packed here with the shared code it imports."""
    if built := os.environ.get("CHARM_PATH"):
        return Path(built)
    return build(charm)


@functools.cache
def build(charm: Path) -> Path:
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools/build.py"), str(charm)],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(done.stdout.split()[-1])


def resources(charm: Path) -> dict[str, str]:
    meta = yaml.safe_load((charm / "charmcraft.yaml").read_text())
    return {name: r["upstream-source"] for name, r in meta["resources"].items()}
