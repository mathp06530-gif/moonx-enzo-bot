"""Idle-cash parking: PAAllW map or a risk-free cash proxy."""

from __future__ import annotations

from pathlib import Path

import pandas as pd


class AllWeatherBook:
    def __init__(self, daily_return: float = 0.0, pa_map: dict[str, float] | None = None) -> None:
        self.daily_return = float(daily_return)
        self.pa_map = dict(pa_map or {})

    @classmethod
    def from_csv(cls, path: str | Path | None, daily_return: float = 0.0) -> AllWeatherBook:
        pa_map: dict[str, float] = {}
        if path:
            df = pd.read_csv(path)
            date_col = "date" if "date" in df.columns else df.columns[0]
            ret_col = "return" if "return" in df.columns else df.columns[1]
            for row in df.itertuples(index=False):
                pa_map[str(getattr(row, date_col))[:10]] = float(getattr(row, ret_col))
        return cls(daily_return=daily_return, pa_map=pa_map)

    def day_return(self, day_str: str) -> float:
        if day_str in self.pa_map:
            return float(self.pa_map[day_str])
        return self.daily_return

    def as_map(self) -> dict[str, float]:
        return self.pa_map

    def accrue(self, cash: float, day_str: str) -> float:
        if cash <= 0.0:
            return cash
        return cash * (1.0 + self.day_return(day_str))
