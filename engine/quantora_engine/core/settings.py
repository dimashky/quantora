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


# "auto": use the ChatGPT sign-in while it can serve the call, else the API key.
LlmBackend = Literal["api_key", "chatgpt", "auto"]


class TierModels(BaseModel):
    """Model ids per tier. Empty means not chosen yet; a call then fails closed."""

    model_config = ConfigDict(extra="forbid")

    light: str = Field(default="", max_length=100)
    reasoning: str = Field(default="", max_length=100)


class LlmModels(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: TierModels = Field(default_factory=TierModels)
    chatgpt: TierModels = Field(default_factory=TierModels)


class ModelPrice(BaseModel):
    """US dollars per one million tokens."""

    model_config = ConfigDict(extra="forbid")

    input: float = Field(ge=0, le=10_000)
    cached_input: float = Field(ge=0, le=10_000)
    output: float = Field(ge=0, le=10_000)


class LlmPrices(BaseModel):
    """A price table the user maintains. `as_of` says when it was copied from the provider."""

    model_config = ConfigDict(extra="forbid")

    as_of: str = Field(default="", max_length=20)
    models: dict[str, ModelPrice] = Field(default_factory=dict)


class Budget(BaseModel):
    """Hard caps. A call that would pass one is refused, never sent. Dollar caps apply to the
    API-key backend; the request and token caps apply to ChatGPT sign-in, which has no price."""

    model_config = ConfigDict(extra="forbid")

    month_usd: float = Field(default=20.0, ge=0, le=100_000)
    day_usd: float = Field(default=2.0, ge=0, le=100_000)
    run_usd: float = Field(default=0.5, ge=0, le=100_000)
    call_usd: float = Field(default=0.1, ge=0, le=100_000)
    chatgpt_day_requests: int = Field(default=200, ge=0, le=1_000_000)
    chatgpt_day_tokens: int = Field(default=2_000_000, ge=0, le=1_000_000_000)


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
    llm_backend: LlmBackend = "api_key"
    llm_models: LlmModels = Field(default_factory=LlmModels)
    llm_prices: LlmPrices = Field(default_factory=LlmPrices)
    budget: Budget = Field(default_factory=Budget)
    llm_confirm_each_run: bool = True
    llm_max_input_chars: int = Field(default=60_000, ge=1_000, le=1_000_000)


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
    llm_backend: LlmBackend | None = None
    llm_models: LlmModels | None = None
    llm_prices: LlmPrices | None = None
    budget: Budget | None = None
    llm_confirm_each_run: bool | None = None
    llm_max_input_chars: int | None = Field(default=None, ge=1_000, le=1_000_000)

    @model_validator(mode="after")
    def _reject_null_for_required_fields(self) -> Self:
        for name in self.model_fields_set - _NULLABLE:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, object]:
        """Only the fields the client actually sent."""
        return self.model_dump(exclude_unset=True)
