"""Locked Super-Fusion constants from the verified 4H study."""

from __future__ import annotations

# Hard safety lock. This flag is not configurable and cannot be overridden.
PAPER_ONLY = True
PAPER_TRADING_LABEL = "PAPER TRADING"

FOUR_H_MS = 4 * 60 * 60 * 1000
DAY_MS = 24 * 60 * 60 * 1000
EIGHT_H_MS = 8 * 60 * 60 * 1000

EUR_USD = 1.08
MIN_ADV_USD = 10_000_000.0
LIQ_EQUITY_FRAC = 0.05
MMR = 0.005

FEE_RT_1X = 0.0014  # MoonX taker 0.14% round-trip
FEE_RT_2X = 0.0028  # 2x stress

DEFAULT_CAPITAL_EUR = 246.0
DEFAULT_PROFILE = "SF_60V4_40Casc"
DEFAULT_ADV_CAP = 0.05
DEFAULT_BAR_CAP = 0.25

V4_MAX_SLOTS = 4
V4_SLOT_ALLOC = 0.25
V4_MAX_BARS = 84
V4_L_CAP = 5.0

CASCADE_DROP = 0.06
CASCADE_OI_STRICT = True
CASCADE_HOLD_BARS = 6
CASCADE_L_CAP = 3.0
CASCADE_MAX_SLOTS = 5
CASCADE_SLOT_ALLOC = 0.20

BASIS_REBAL_DAYS = 7
BASIS_TOP_K = 5
BASIS_TARGET_LEV = 3.0
BASIS_DVOL_MAX = 75.0
BASIS_RV_MAX = 0.85

VRP_L_CAP = 3.0
VRP_MAX_SLOTS = 4
VRP_SLOT_ALLOC = 0.25
VRP_HOLD_BARS = 42
VRP_TOP_K = 2
VRP_RV_BARS = 84
VRP_BETA_BARS = 180

BINANCE_FAPI = "https://fapi.binance.com"
DERIBIT_API = "https://www.deribit.com/api/v2"
