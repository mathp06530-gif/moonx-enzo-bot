"""Verified 40-perp USD-M universe used by Super-Fusion V7."""

from __future__ import annotations

# Exact 40 pairs from the leak-free V7 champion backtest.
UNIVERSE_40: tuple[str, ...] = (
    "1000PEPEUSDT",
    "AAVEUSDT",
    "ADAUSDT",
    "ALGOUSDT",
    "APTUSDT",
    "ARBUSDT",
    "ATOMUSDT",
    "AVAXUSDT",
    "BCHUSDT",
    "BNBUSDT",
    "BTCUSDT",
    "CRVUSDT",
    "DOGEUSDT",
    "DOTUSDT",
    "DYDXUSDT",
    "ETCUSDT",
    "ETHUSDT",
    "FILUSDT",
    "FTMUSDT",
    "GALAUSDT",
    "HBARUSDT",
    "IMXUSDT",
    "INJUSDT",
    "LDOUSDT",
    "LINKUSDT",
    "LTCUSDT",
    "MANAUSDT",
    "MKRUSDT",
    "NEARUSDT",
    "OPUSDT",
    "RUNEUSDT",
    "SANDUSDT",
    "SNXUSDT",
    "SOLUSDT",
    "SUIUSDT",
    "TRXUSDT",
    "UNIUSDT",
    "VETUSDT",
    "XLMUSDT",
    "XRPUSDT",
)

BTC_SYMBOL = "BTCUSDT"
UNIVERSE_SIZE = 40


def symbol_index(symbols: list[str] | tuple[str, ...] | None = None) -> dict[str, int]:
    names = list(symbols) if symbols is not None else list(UNIVERSE_40)
    return {sym: i for i, sym in enumerate(names)}


def assert_v7_universe(symbols: list[str] | tuple[str, ...]) -> None:
    got = tuple(symbols)
    if got != UNIVERSE_40 and set(got) != set(UNIVERSE_40):
        missing = [s for s in UNIVERSE_40 if s not in set(got)]
        extra = [s for s in got if s not in set(UNIVERSE_40)]
        raise RuntimeError(
            "PAPER TRADING V7 universe mismatch: "
            f"loaded={len(got)} expected={UNIVERSE_SIZE} missing={missing} extra={extra}"
        )
    if len(got) != UNIVERSE_SIZE:
        raise RuntimeError(f"PAPER TRADING V7 universe_size must be {UNIVERSE_SIZE}, got {len(got)}")
