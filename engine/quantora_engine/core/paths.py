"""Locations of Quantora's on-disk data."""

import os
from dataclasses import dataclass
from pathlib import Path

ENV_VAR = "QUANTORA_DATA_DIR"


@dataclass(frozen=True)
class DataPaths:
    root: Path
    market_db: Path
    app_db: Path
    tmp: Path
    logs: Path
    cache: Path

    @classmethod
    def from_root(cls, root: Path) -> "DataPaths":
        return cls(
            root=root,
            market_db=root / "market.duckdb",
            app_db=root / "app.sqlite",
            tmp=root / "tmp",
            logs=root / "logs",
            cache=root / "cache",
        )

    @classmethod
    def from_env(cls) -> "DataPaths":
        override = os.environ.get(ENV_VAR)
        if override:
            return cls.from_root(Path(override).expanduser())
        return cls.from_root(Path.home() / "Library" / "Application Support" / "Quantora")

    def ensure(self) -> None:
        for d in (self.root, self.tmp, self.logs, self.cache, self.models, self.model_tmp):
            d.mkdir(parents=True, exist_ok=True)
        (self.models / ".partial").mkdir(parents=True, exist_ok=True)

    @property
    def models(self) -> Path:
        return self.root / "models"

    @property
    def model_tmp(self) -> Path:
        return self.tmp / "models"
