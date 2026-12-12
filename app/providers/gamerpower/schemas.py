"""GamerPower response DTOs.

API documentation: https://www.gamerpower.com/api-read
This adapter requests the documented active-giveaways collection without query
filters; platform and giveaway-type selection are performed locally.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


class GamerPowerGiveawayDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    id: str | int
    title: str
    worth: str | None = None
    description: str = ""
    instructions: str = ""
    open_giveaway_url: str | None = None
    gamerpower_url: str | None = None
    type: str | None = None
    platforms: str | list[str] | None = None
    end_date: Any = None
    published_date: Any = None
    status: str = "Active"

    @field_validator("title")
    @classmethod
    def title_required(cls, value: str) -> str:
        if not value:
            raise ValueError("giveaway title is required")
        return value

    @property
    def platform_names(self) -> list[str]:
        if isinstance(self.platforms, list):
            return [value.strip() for value in self.platforms if value.strip()]
        if isinstance(self.platforms, str):
            return [value.strip() for value in self.platforms.split(",") if value.strip()]
        return []
