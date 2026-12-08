"""Errors the Chronos worker raises. This module does not import torch."""

from quantora_protocol.guard import NetworkAttempt
from quantora_protocol.runtime import AdapterError

__all__ = ["AdapterError", "NetworkAttempt"]
