"""Deterministic offline fixtures for tests and CLI smoke runs."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from superfusion.constants import FOUR_H_MS
from superfusion.data.cache import ParquetCache
from superfusion.universe import UNIVERSE_40


def _closed_4h_index(n_bars: int, end_ms: int | None = None) -> np.ndarray:
    if end_ms is None:
        now = pd.Timestamp.now(tz="UTC")
        floored = now.floor("4h")
        end_ms = int(floored.value // 10**6) - FOUR_H_MS
    start = end_ms - (n_bars - 1) * FOUR_H_MS
    return np.arange(start, end_ms + 1, FOUR_H_MS, dtype=np.int64)


def build_fixture_frames(
    symbols: tuple[str, ...] | None = None,
    n_bars: int = 420,
    seed: int = 7,
) -> dict[str, pd.DataFrame]:
    symbols = symbols or UNIVERSE_40[:16]
    rng = np.random.default_rng(seed)
    times = _closed_4h_index(n_bars)
    klines, premium, funding, metrics = [], [], [], []
    base_px = {
        "BTCUSDT": 65000.0,
        "ETHUSDT": 3200.0,
        "BNBUSDT": 580.0,
        "SOLUSDT": 140.0,
    }
    for i, sym in enumerate(symbols):
        px = float(base_px.get(sym, 20.0 + 3.0 * i))
        oi = 5.0e7 if sym == "BTCUSDT" else 8.0e6
        for t in times:
            shock = float(rng.normal(0.0, 0.012))
            # Occasional cascade-like dump with OI flush and volume spike.
            if rng.random() < 0.012:
                shock = -0.07 - float(rng.random()) * 0.03
                oi *= 0.96
                vol_mult = 3.2
            else:
                oi *= 1.0 + float(rng.normal(0.0, 0.004))
                vol_mult = 1.0
            o = px
            c = max(0.01, px * (1.0 + shock))
            h = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.004))))
            low_px = min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.004))))
            qv = (18_000_000.0 if sym == "BTCUSDT" else 12_000_000.0) * vol_mult
            klines.append(
                {
                    "open_time": int(t),
                    "symbol": sym,
                    "open": o,
                    "high": h,
                    "low": low_px,
                    "close": c,
                    "volume": qv / max(c, 1e-9),
                    "close_time": int(t + FOUR_H_MS - 1),
                    "quote_volume": qv,
                    "taker_buy_quote_volume": qv * float(np.clip(0.5 + shock * 4.0, 0.05, 0.95)),
                }
            )
            premium.append({"open_time": int(t), "symbol": sym, "close": float(rng.normal(0.0002, 0.0008))})
            metrics.append({"open_time": int(t), "symbol": sym, "sum_open_interest": max(oi, 1.0)})
            if int(t) % (8 * 60 * 60 * 1000) == 0:
                funding.append(
                    {
                        "funding_time": int(t),
                        "symbol": sym,
                        "funding_rate": float(rng.normal(0.0001, 0.00015)),
                    }
                )
            px = c
    dvol = pd.DataFrame(
        {
            "open_time": times[::2],
            "btc_dvol_close": 48.0 + 6.0 * np.sin(np.linspace(0, 8, len(times[::2]))),
        }
    )
    return {
        "klines_4h": pd.DataFrame(klines),
        "premium_4h": pd.DataFrame(premium),
        "funding": pd.DataFrame(funding),
        "metrics_4h": pd.DataFrame(metrics),
        "dvol": dvol,
    }


def write_fixtures(cache_dir: Path, symbols: tuple[str, ...] | None = None, n_bars: int = 420) -> dict[str, pd.DataFrame]:
    cache = ParquetCache(cache_dir)
    frames = build_fixture_frames(symbols=symbols, n_bars=n_bars)
    for name, df in frames.items():
        cache.save(name, df)
    return frames
