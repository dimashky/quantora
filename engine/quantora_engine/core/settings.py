"""User settings: the full `Settings` model and the partial `SettingsPatch` used by PUT."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Theme = Literal["dark", "daylight"]
UpDown = Literal["standard", "colorblind"]
# Values older builds stored for `updown`, read as their current names.
LEGACY_UPDOWN = {"green_red": "standard", "red_green": "colorblind"}
DisplayTz = Literal["exchange", "local", "utc"]
Sessions = Literal["regular", "all"]  # same values as the /bars `sessions` param
ProfileName = Literal["economy", "balanced", "performance"]
NetworkMode = Literal["offline", "sync", "hybrid"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: Theme = "dark"
    updown: UpDown = "standard"
    display_tz: DisplayTz = "exchange"
    default_tf: str = Field(default="1D", min_length=1)
    sessions: Sessions = "regular"
    profile_override: ProfileName | None = None
    network_mode: NetworkMode = "offline"
    audit_retention_days: int = Field(default=180, ge=1)
    refresh_on_launch: bool = False
    onboarded: bool = False


_NULLABLE = frozenset({"profile_override"})


class SettingsPatch(BaseModel):
    """Any subset of `Settings`. Only fields that may be null in `Settings` accept null."""

    model_config = ConfigDict(extra="forbid")

    theme: Theme | None = None
    updown: UpDown | None = None
    display_tz: DisplayTz | None = None
    default_tf: str | None = Field(default=None, min_length=1)
    sessions: Sessions | None = None
    profile_override: ProfileName | None = None
    network_mode: NetworkMode | None = None
    audit_retention_days: int | None = Field(default=None, ge=1)
    refresh_on_launch: bool | None = None
    onboarded: bool | None = None

    @model_validator(mode="after")
    def _reject_null_for_required_fields(self) -> Self:
        for name in self.model_fields_set - _NULLABLE:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, object]:
        """Only the fields the client actually sent."""
        return self.model_dump(exclude_unset=True)
