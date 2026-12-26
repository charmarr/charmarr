# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from pydantic import BaseModel, Field

from arrna import Fact


class QualityProfile(BaseModel, frozen=True):
    id: int
    name: str


class QualityProfiles(Fact):
    profiles: tuple[QualityProfile, ...] = ()


class MediaManagerData(BaseModel):
    """What this app publishes to request managers. Fields as in charmarr-lib."""

    api_url: str = Field(description="Full API URL (e.g., http://radarr:7878)")
    api_key_secret_id: str = Field(description="Juju secret ID containing API key")
    manager: str = Field(description="Type of media manager")
    instance_name: str = Field(description="Juju app name (e.g., radarr-4k)")
    base_path: str | None = Field(default=None, description="URL base path if configured")
    quality_profiles: list[QualityProfile]
    root_folders: list[str]
    variant: Literal["standard", "4k", "anime"] = "standard"
