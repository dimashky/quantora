"""Pinned Kronos code and weight identities. This module does not import torch."""

from __future__ import annotations

CODE_REPO = "shiyu-coder/Kronos"
CODE_COMMIT = "67b630e67f6a18c9e9be918d9b4337c960db1e9a"
MODEL_REPO = "NeoQuasar/Kronos-base"
MODEL_REVISION = "2b554741eca47781b64468546e77fef3e85130e6"
TOKENIZER_REPO = "NeoQuasar/Kronos-Tokenizer-base"
TOKENIZER_REVISION = "0e0117387f39004a9016484a186a908917e22426"
MAX_CONTEXT = 512
OUTPUT_CHANNELS = ("open", "high", "low", "close", "volume", "amount")
ADAPTER_VERSION = "0.1.0"
