"""Stdio entry point. `python -m quantora_chronos` serves until the engine closes stdin."""

from quantora_protocol.runtime import serve

from quantora_chronos.adapter import ChronosAdapter

serve(ChronosAdapter())
