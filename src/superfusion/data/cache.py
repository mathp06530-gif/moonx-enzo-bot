"""Local parquet cache so repeated PAPER TRADING runs do not hammer public APIs."""

from __future__ import annotations

from pathlib import Path

import pandas as pd


class ParquetCache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, name: str) -> Path:
        return self.root / f"{name}.parquet"

    def load(self, name: str) -> pd.DataFrame | None:
        path = self.path_for(name)
        if not path.exists():
            return None
        return pd.read_parquet(path)

    def save(self, name: str, df: pd.DataFrame) -> Path:
        path = self.path_for(name)
        df.to_parquet(path, index=False)
        return path

    def upsert(self, name: str, df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
        existing = self.load(name)
        if existing is None or existing.empty:
            merged = df.copy()
        else:
            merged = pd.concat([existing, df], ignore_index=True)
        merged = merged.drop_duplicates(keys, keep="last").sort_values(keys).reset_index(drop=True)
        self.save(name, merged)
        return merged
