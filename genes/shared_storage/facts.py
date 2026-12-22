# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from arrna import Fact, Settings

type BackendType = Literal["storage-class", "native-nfs", "hostpath"]
type CheckResult = Literal["passed", "failed"]


class StorageSettings(Settings):
    backend_type: str = ""
    storage_class: str = ""
    size: str = "100Gi"
    nfs_server: str = ""
    nfs_path: str = ""
    hostpath: str = ""
    access_mode: str = "ReadWriteMany"
    puid: int = 1000
    pgid: int = 1000
    cleanup_on_remove: bool = True


class Backend(Fact):
    """Where the media lives: configured completely, and the same kind as what exists."""

    type: BackendType
    size: str
    access_mode: str
    storage_class: str = ""
    nfs_server: str = ""
    nfs_path: str = ""
    hostpath: str = ""


class ExistingClaim(BaseModel, frozen=True):
    storage_class: str
    """Empty for a claim bound to our own volume."""
    requested: str
    phase: str | None = None


class ExistingVolume(BaseModel, frozen=True):
    source: Literal["nfs", "hostPath", "other"]
    phase: str | None = None


class Volume(Fact):
    """The shared claim and our own volume as they are. None means it does not exist."""

    claim: ExistingClaim | None = None
    pv: ExistingVolume | None = None


class CheckJob(BaseModel, frozen=True):
    name: str
    puid: int
    pgid: int
    created: datetime
    result: CheckResult | None = None
    """None while it runs."""


class CheckJobs(Fact):
    """Every permission check Job there is, and the time they were looked at."""

    jobs: tuple[CheckJob, ...] = ()
    now: datetime


class PermissionCheck(Fact):
    """The newest finished check for the configured user and group."""

    passed: bool
    puid: int
    pgid: int
