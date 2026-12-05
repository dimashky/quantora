"""Engine errors, written in plain user-facing language."""


class EngineError(Exception):
    status: int = 400

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


class _FixedCodeError(EngineError):
    default_code: str = "engine.error"

    def __init__(self, message: str, hint: str | None = None, code: str | None = None) -> None:
        super().__init__(code or self.default_code, message, hint)


class NotFound(_FixedCodeError):
    status = 404
    default_code = "not_found"


class BlockedByNetworkMode(_FixedCodeError):
    status = 409
    default_code = "network.blocked"


class OverBudget(_FixedCodeError):
    status = 422
    default_code = "resources.over_budget"


class MigrationFailed(_FixedCodeError):
    status = 500
    default_code = "store.migration_failed"


class StoreUnavailable(_FixedCodeError):
    """A database couldn't be opened; `store.locked` when another process holds it."""

    status = 503
    default_code = "store.unavailable"


class ProviderError(EngineError):
    """Data provider problem; code looks like `provider.missing_credentials`."""

    status = 502

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        if not code.startswith("provider."):
            raise ValueError("ProviderError codes must start with 'provider.'")
        super().__init__(code, message, hint)


class Unauthorized(_FixedCodeError):
    status = 401
    default_code = "security.unauthorized"


class BadHost(_FixedCodeError):
    status = 403
    default_code = "security.bad_host"


class UnsupportedHardware(_FixedCodeError):
    status = 422
    default_code = "hardware.unsupported"


class UnknownTaskType(_FixedCodeError):
    status = 400
    default_code = "tasks.unknown_type"


class InvalidTaskState(_FixedCodeError):
    status = 409
    default_code = "tasks.invalid_state"


class NotAwaitingConfirmation(_FixedCodeError):
    status = 409
    default_code = "task.not_awaiting_confirmation"


class InstrumentBusy(_FixedCodeError):
    status = 409
    default_code = "instruments.busy"


class ShuttingDown(_FixedCodeError):
    status = 503
    default_code = "engine.shutting_down"
