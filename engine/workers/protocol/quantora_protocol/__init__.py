"""JSON-line protocol for a model worker. No torch."""

from quantora_protocol.messages import ProtocolError, dump_line, parse_line

PROTOCOL_VERSION = 1

__all__ = ["PROTOCOL_VERSION", "ProtocolError", "dump_line", "parse_line"]
