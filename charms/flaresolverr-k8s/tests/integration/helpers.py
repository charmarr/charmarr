# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Commands into the model for FlareSolverr's tests, and how to build what they deploy."""

import functools
import os
import shlex
import subprocess
import sys
from pathlib import Path

import jubilant
import yaml

CHARM_DIR = Path(__file__).resolve().parents[2]
ROOT = CHARM_DIR.parents[1]
FLARESOLVERR = "flaresolverr"
URL = "http://localhost:8191"
METRICS_URL = "http://localhost:8192/metrics"


def settle(juju: jubilant.Juju) -> None:
    """All apps active and quiet. On failure, what the agents logged, as CI keeps nothing else."""
    try:
        juju.wait(
            lambda s: jubilant.all_active(s) and jubilant.all_agents_idle(s),
            error=jubilant.any_error,
            timeout=900,
            delay=3,
            successes=3,
        )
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


def get(juju: jubilant.Juju, url: str) -> tuple[int, str]:
    """The status code and body of a GET from inside FlareSolverr's pod."""
    command = ["curl", "-s", "--max-time", "10", "-w", r"\n%{http_code}"]
    # Juju runs this through a shell, which would cut a URL at its first `&`.
    done = juju.exec(*command, shlex.quote(url), unit=f"{FLARESOLVERR}/0")
    body, code = done.stdout.rsplit("\n", 1)
    return int(code), body


# --- building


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
