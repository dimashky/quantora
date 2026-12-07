"""Plain-language errors for the model platform."""

from quantora_engine.core.errors import EngineError


class ModelError(EngineError):
    def __init__(
        self, code: str, message: str, hint: str | None = None, *, status: int = 400
    ) -> None:
        super().__init__(code, message, hint)
        self.status = status


class ChecksumMismatch(ModelError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__("models.checksum_mismatch", message, hint, status=409)


class NotEnoughDisk(ModelError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__("models.not_enough_disk", message, hint, status=409)
