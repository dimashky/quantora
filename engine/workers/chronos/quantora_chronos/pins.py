"""Pinned Chronos-Bolt identities. This module does not import torch."""

from __future__ import annotations

MODEL_REPO = "amazon/chronos-bolt-small"
MODEL_REVISION = "772f3d25d38aec6d914c8949dab4462e2d46f5d8"
CONTEXT_LENGTH = 2048
PREDICTION_LENGTH = 64
QUANTILES = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
ADAPTER_VERSION = "0.1.0"
