"""The stdin control channel from the Tauri shell: one JSON object per line.

The first line must be `init` (token + secrets). After that the shell may send
`secret.update` and `shutdown`; EOF means the shell is gone and also shuts the engine down.
Messages carry secrets, so errors and logs describe a bad message by field and error type,
never by its content.
"""

import logging
import threading
from collections.abc import Callable
from typing import Annotated, Literal, TextIO

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from quantora_engine.core.errors import EngineError

log = logging.getLogger(__name__)

MIN_TOKEN_LEN = 32


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class InitMessage(_Message):
    type: Literal["init"]
    token: str = Field(min_length=MIN_TOKEN_LEN)
    secrets: dict[str, str] = Field(default_factory=dict)


class SecretUpdate(_Message):
    type: Literal["secret.update"]
    name: str
    value: str | None


class Shutdown(_Message):
    type: Literal["shutdown"]


_INIT = TypeAdapter(InitMessage)
_MESSAGE: TypeAdapter[SecretUpdate | Shutdown] = TypeAdapter(
    Annotated[SecretUpdate | Shutdown, Field(discriminator="type")]
)


def _describe(exc: ValidationError) -> str:
    """Where and why validation failed, without the input values."""
    parts = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = ".".join(str(p) for p in err["loc"]) or "message"
        parts.append(f"{loc}: {err['type']}")
    return "; ".join(parts)


def _bad_init(detail: str) -> EngineError:
    return EngineError(
        "control.bad_init",
        f"The engine did not receive a valid init message ({detail}).",
        hint="The engine must be started by the Quantora app.",
    )


class ControlChannel:
    def __init__(
        self,
        stream: TextIO,
        on_secret: Callable[[str, str | None], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        self._stream = stream
        self._on_secret = on_secret
        self._on_shutdown = on_shutdown

    def read_init(self) -> InitMessage:
        """Read the first line, which must be the init message; raises `control.bad_init`."""
        line = self._stream.readline()
        if not line:
            raise _bad_init("input closed before the init message")
        try:
            return _INIT.validate_json(line)
        except ValidationError as exc:
            raise _bad_init(_describe(exc)) from None

    def run_forever(self) -> None:
        """Handle messages until `shutdown` or EOF, then call `on_shutdown` once.

        `on_shutdown` runs however the loop ends: a thread that died silently would leave
        the engine serving with nobody reading stdin. Undecodable input or an unexpected
        error is treated as fatal (logged by type and message, never the line).
        """
        try:
            self._dispatch_lines()
        except Exception:
            log.exception("Control channel failed; shutting down.")
        finally:
            self._on_shutdown()

    def _dispatch_lines(self) -> None:
        for line in self._stream:
            if not line.strip():
                continue
            try:
                msg = _MESSAGE.validate_json(line)
            except ValidationError as exc:
                log.warning("Ignored a malformed control message (%s).", _describe(exc))
                continue
            if isinstance(msg, Shutdown):
                log.info("Shutdown requested over the control channel.")
                return
            try:
                self._on_secret(msg.name, msg.value)
            except ValueError as exc:
                log.warning("Ignored secret.update for %s: %s", msg.name, exc)
        log.info("Control channel closed (EOF); shutting down.")

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="quantora-control", daemon=True)
        thread.start()
        return thread
