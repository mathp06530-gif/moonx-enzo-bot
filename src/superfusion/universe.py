"""Verified 40-perp USD-M universe used by Super-Fusion."""

from __future__ import annotations

UNIVERSE_40: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "DOTUSDT",
    "LTCUSDT",
    "BCHUSDT",
    "TRXUSDT",
    "TONUSDT",
    "NEARUSDT",
    "APTUSDT",
    "ARBUSDT",
    "OPUSDT",
    "SUIUSDT",
    "INJUSDT",
    "FILUSDT",
    "ATOMUSDT",
    "UNIUSDT",
    "AAVEUSDT",
    "ETCUSDT",
    "XLMUSDT",
    "ALGOUSDT",
    "HBARUSDT",
    "ICPUSDT",
    "RENDERUSDT",
    "FETUSDT",
    "WLDUSDT",
    "TIAUSDT",
    "SEIUSDT",
    "STXUSDT",
    "IMXUSDT",
    "GRTUSDT",
    "SANDUSDT",
    "MANAUSDT",
    "EGLDUSDT",
)

BTC_SYMBOL = "BTCUSDT"


def symbol_index(symbols: list[str] | tuple[str, ...] | None = None) -> dict[str, int]:
    names = list(symbols) if symbols is not None else list(UNIVERSE_40)
    return {sym: i for i, sym in enumerate(names)}
