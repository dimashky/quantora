"""Stdio entry point. `python -m quantora_kronos` serves until the engine closes stdin."""

from quantora_protocol.runtime import serve

from quantora_kronos.adapter import KronosAdapter

serve(KronosAdapter())
