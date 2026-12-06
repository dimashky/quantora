"""Analysis errors, in plain user-facing language."""

from quantora_engine.core.errors import _FixedCodeError


class BadParams(_FixedCodeError):
    status = 422
    default_code = "analysis.bad_params"


class WindowTooLarge(_FixedCodeError):
    status = 422
    default_code = "analysis.window_too_large"


class DataChanged(_FixedCodeError):
    status = 409
    default_code = "analysis.data_changed"


class NoVolumeData(_FixedCodeError):
    status = 422
    default_code = "analysis.no_volume"
