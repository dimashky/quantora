"""One JSON object per line. Unknown fields and unknown types are rejected."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

MAX_LINE = 1024 * 1024


class ProtocolError(Exception):
    """A line is not a message this protocol understands."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Init(_Strict):
    type: Literal["init"] = "init"
    protocol: int
    model_id: str
    backend: Literal["mps", "cpu"]
    weights_dir: str
    run_root: str
    threads: int
    log_level: str


class ForecastParams(_Strict):
    horizon: int
    samples: int
    sample_batch: int
    seed: int
    sampling: dict[str, float | int]
    channels: list[str]
    quantiles: list[float] | None = None
    tz: str = "UTC"


class ForecastCmd(_Strict):
    type: Literal["forecast"] = "forecast"
    run_id: str
    out_dir: str
    files: dict[str, str]
    params: ForecastParams


class Cancel(_Strict):
    type: Literal["cancel"] = "cancel"
    run_id: str


class Unload(_Strict):
    type: Literal["unload"] = "unload"


class Fallback(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    origin: str = Field(alias="from")
    to: str
    reason_code: str


class Versions(_Strict):
    python: str
    torch: str
    adapter: str


class Ready(_Strict):
    type: Literal["ready"] = "ready"
    protocol: int
    model_id: str
    backend: Literal["mps", "cpu"]
    device: str
    fallback: Fallback | None
    versions: Versions
    load_ms: int
    footprint_bytes: int
    outputs: Literal["sample_paths", "quantiles"]


class Batch(_Strict):
    type: Literal["batch"] = "batch"
    run_id: str
    index: int
    first_sample: int
    count: int
    file: str
    ms: int


class Done(_Strict):
    type: Literal["done"] = "done"
    run_id: str
    ms_total: int
    samples: int


class Cancelled(_Strict):
    type: Literal["cancelled"] = "cancelled"
    run_id: str
    completed_samples: int


class ErrorMsg(_Strict):
    type: Literal["error"] = "error"
    run_id: str | None
    code: Literal[
        "mps_unsupported_op",
        "mps_oom",
        "oom",
        "bad_input",
        "bad_output",
        "network_attempt",
        "internal",
    ]
    message: str
    retryable_on_cpu: bool

    @field_validator("message")
    @classmethod
    def _short(cls, value: str) -> str:
        if len(value) > 500:
            raise ValueError("message is longer than 500 characters")
        return value


class Bye(_Strict):
    type: Literal["bye"] = "bye"


Message = Annotated[
    Init | ForecastCmd | Cancel | Unload | Ready | Batch | Done | Cancelled | ErrorMsg | Bye,
    Field(discriminator="type"),
]

_MESSAGES: TypeAdapter[Message] = TypeAdapter(Message)


def dump_line(message: BaseModel) -> str:
    return message.model_dump_json(by_alias=True)


def parse_line(line: str) -> Message:
    payload = line[:-1] if line.endswith("\n") else line
    if payload.endswith("\r"):
        payload = payload[:-1]
    # 1 MiB is a byte cap. A shorter character count can still exceed it.
    if len(payload.encode()) > MAX_LINE:
        raise ProtocolError("The line is longer than 1 MiB.")
    try:
        return _MESSAGES.validate_json(payload)
    except ValidationError as exc:
        raise ProtocolError("The line is not a valid protocol message.") from exc
