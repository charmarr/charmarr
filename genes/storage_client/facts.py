# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import BaseModel, Field

from arrna import Fact


class MediaStorageData(BaseModel):
    """What the storage charm publishes. Fields as in charmarr-lib."""

    pvc_name: str = Field(description="Name of the shared PVC to mount")
    mount_path: str = Field(default="/data", description="Where containers mount it")
    puid: int = Field(default=1000, description="User ID that owns the files")
    pgid: int = Field(default=1000, description="Group ID that owns the files")


class RunAs(Fact):
    """The user and group the workload runs as, so its files match the shared storage."""

    uid: int
    gid: int


class Mounted(Fact):
    """Where the app's pod template mounts the shared storage now, in any container."""

    paths: tuple[str, ...]
