"""YAML + CLI configuration for PAPER TRADING runs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from superfusion.constants import (
    DEFAULT_ADV_CAP,
    DEFAULT_BAR_CAP,
    DEFAULT_CAPITAL_EUR,
    DEFAULT_PROFILE,
    PAPER_TRADING_LABEL,
)
from superfusion.profiles import get_profile
from superfusion.safety import assert_paper_only


@dataclass
class AppConfig:
    profile: str = DEFAULT_PROFILE
    capital_eur: float = DEFAULT_CAPITAL_EUR
    fee_stress: int = 1
    adv_cap_frac: float = DEFAULT_ADV_CAP
    bar_cap_frac: float = DEFAULT_BAR_CAP
    use_capacity_caps: bool = True
    all_weather_daily_return: float = 0.0
    pa_map_csv: str | None = None
    cache_dir: Path = Path("data/cache")
    fixture_mode: bool = False
    lookback_days: int = 220
    request_timeout_s: float = 20.0
    max_retries: int = 5
    prediction_parquet: str | None = None
    model_path: Path = Path("models/v4_ensemble.joblib")
    train_if_missing: bool = True
    state_dir: Path = Path("state")
    paper_state: Path = Path("state/paper_state.json")
    trades_jsonl: Path = Path("state/trades.jsonl")
    trades_csv: Path = Path("state/trades.csv")
    equity_csv: Path = Path("state/equity.csv")
    html_path: Path = Path("reports/paper_dashboard.html")
    symbols: tuple[str, ...] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def fee_rt(self) -> float:
        from superfusion.constants import FEE_RT_1X, FEE_RT_2X

        if self.fee_stress == 2:
            return FEE_RT_2X
        if self.fee_stress != 1:
            raise ValueError("fee_stress must be 1 or 2")
        return FEE_RT_1X

    def validate(self) -> None:
        assert_paper_only()
        get_profile(self.profile)
        if self.capital_eur <= 0:
            raise ValueError("capital_eur must be positive")
        if self.fee_stress not in (1, 2):
            raise ValueError("fee_stress must be 1 or 2")
        if self.adv_cap_frac not in (0.02, 0.05) and not (0.0 < self.adv_cap_frac <= 0.25):
            raise ValueError("adv_cap_frac must be a positive capacity fraction")


def load_config(path: str | Path | None = None) -> AppConfig:
    assert_paper_only()
    cfg = AppConfig()
    cfg_path = Path(path) if path else Path("config.yaml")
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if str(raw.get("mode", PAPER_TRADING_LABEL)).upper() not in {
            "PAPER_TRADING",
            "PAPER TRADING",
        }:
            raise ValueError("config mode must be PAPER_TRADING")
        if raw.get("paper_only") is False:
            raise ValueError("paper_only cannot be disabled")
        cfg.profile = str(raw.get("profile", cfg.profile))
        cfg.capital_eur = float(raw.get("capital_eur", cfg.capital_eur))
        cfg.fee_stress = int(raw.get("fee_stress", cfg.fee_stress))
        cfg.adv_cap_frac = float(raw.get("adv_cap_frac", cfg.adv_cap_frac))
        cfg.bar_cap_frac = float(raw.get("bar_cap_frac", cfg.bar_cap_frac))
        cfg.use_capacity_caps = bool(raw.get("use_capacity_caps", cfg.use_capacity_caps))
        aw = raw.get("all_weather") or {}
        cfg.all_weather_daily_return = float(aw.get("daily_return", 0.0))
        cfg.pa_map_csv = aw.get("pa_map_csv")
        data = raw.get("data") or {}
        cfg.cache_dir = Path(data.get("cache_dir", cfg.cache_dir))
        cfg.fixture_mode = bool(data.get("fixture_mode", cfg.fixture_mode))
        cfg.lookback_days = int(data.get("lookback_days", cfg.lookback_days))
        cfg.request_timeout_s = float(data.get("request_timeout_s", cfg.request_timeout_s))
        cfg.max_retries = int(data.get("max_retries", cfg.max_retries))
        v4 = raw.get("v4") or {}
        cfg.prediction_parquet = v4.get("prediction_parquet")
        cfg.model_path = Path(v4.get("model_path", cfg.model_path))
        cfg.train_if_missing = bool(v4.get("train_if_missing", cfg.train_if_missing))
        st = raw.get("state") or {}
        cfg.state_dir = Path(st.get("dir", cfg.state_dir))
        cfg.paper_state = Path(st.get("paper_state", cfg.paper_state))
        cfg.trades_jsonl = Path(st.get("trades_jsonl", cfg.trades_jsonl))
        cfg.trades_csv = Path(st.get("trades_csv", cfg.trades_csv))
        cfg.equity_csv = Path(st.get("equity_csv", cfg.equity_csv))
        rp = raw.get("report") or {}
        cfg.html_path = Path(rp.get("html_path", cfg.html_path))
    cfg.validate()
    return cfg
