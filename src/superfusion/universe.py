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

# Binance USD-M perpetuals that are SETTLING after the FTM->S and MKR->SKY migrations.
# Live paper trading keeps the original V7 tickers and does not substitute SUSDT/SKYUSDT.
V7_DELISTED_SYMBOLS = frozenset({"FTMUSDT", "MKRUSDT"})
V7_ACTIVE_UNIVERSE: tuple[str, ...] = tuple(sym for sym in UNIVERSE_40 if sym not in V7_DELISTED_SYMBOLS)
V7_ACTIVE_UNIVERSE_SIZE = len(V7_ACTIVE_UNIVERSE)


def symbol_index(symbols: list[str] | tuple[str, ...] | None = None) -> dict[str, int]:
    names = list(symbols) if symbols is not None else list(UNIVERSE_40)
    return {sym: i for i, sym in enumerate(names)}


def assert_v7_universe(symbols: list[str] | tuple[str, ...]) -> None:
    """Require every active V7 symbol. Delisted V7 names may be absent."""
    got = tuple(symbols)
    got_set = set(got)
    allowed = set(V7_ACTIVE_UNIVERSE) | set(V7_DELISTED_SYMBOLS)
    missing = [s for s in V7_ACTIVE_UNIVERSE if s not in got_set]
    extra = [s for s in got if s not in allowed]
    if missing or extra:
        raise RuntimeError(
            "PAPER TRADING V7 universe mismatch: "
            f"loaded={len(got)} expected={V7_ACTIVE_UNIVERSE_SIZE} missing={missing} extra={extra}"
        )
    active_loaded = [s for s in got if s in set(V7_ACTIVE_UNIVERSE)]
    if len(active_loaded) != V7_ACTIVE_UNIVERSE_SIZE:
        raise RuntimeError(
            f"PAPER TRADING V7 universe_size must be {V7_ACTIVE_UNIVERSE_SIZE}, got {len(active_loaded)}"
        )
    if len(got) != len(got_set):
        raise RuntimeError("PAPER TRADING V7 universe contains duplicate symbols")
