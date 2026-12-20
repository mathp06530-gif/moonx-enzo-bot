"""Synchronized 4H Super-Fusion PAPER TRADING portfolio."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from superfusion.constants import (
    BASIS_REBAL_DAYS,
    BASIS_TOP_K,
    CASCADE_DROP,
    CASCADE_HOLD_BARS,
    CASCADE_OI_STRICT,
    DAY_MS,
    FOUR_H_MS,
    PAPER_TRADING_LABEL,
)
from superfusion.data.market import MarketData
from superfusion.engines.basis_carry import build_basis_indicators
from superfusion.engines.cascade import build_cascade_arrays
from superfusion.engines.v4_sniper import build_v4_signals, prepare_v4_predictions
from superfusion.engines.vrp_altbeta import build_vrp_arrays
from superfusion.paper.sleeves import AllWeatherSleeve, BasisCarrySleeve, CascadeSleeve, V4Sleeve
from superfusion.paper.vrp_sleeve import VRPSleeve
from superfusion.profiles import Profile, get_profile, resolve_sleeve_l_cap
from superfusion.safety import assert_paper_only


class PaperPortfolio:
    def __init__(
        self,
        mkt: MarketData,
        profile: Profile,
        capital: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        pa_map: dict[str, float] | None,
        aw_default: float = 0.0,
        sig_by_ms: dict | None = None,
        prediction_parquet: str | None = None,
        model_path: str | None = None,
        train_if_missing: bool = True,
        cache_dir: str | Path | None = None,
    ) -> None:
        assert_paper_only()
        self.mkt = mkt
        self.profile = profile
        self.capital = float(capital)
        self.fee_rt = float(fee_rt)
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.pa_map = pa_map if pa_map is not None else {}
        self.aw_default = float(aw_default)
        self.casc = build_cascade_arrays(mkt)
        self.bc_ind = build_basis_indicators(mkt)
        self.vrp = build_vrp_arrays(mkt)
        if sig_by_ms is None:
            pred, features, regime = prepare_v4_predictions(
                mkt,
                prediction_parquet=prediction_parquet,
                model_path=model_path,
                train_if_missing=train_if_missing,
                cache_dir=cache_dir,
            )
            self.sig_by_ms = build_v4_signals(pred, regime, features, mkt)
        else:
            self.sig_by_ms = sig_by_ms
        self.sleeves: dict[str, Any] = {}
        self._build_sleeves()
        self.vault_eq = 0.0
        self.total_hwm = float(capital)
        self.pending_sweep = 0.0
        self.last_bar_ms: int | None = None
        self.equity_history: list[dict[str, Any]] = []
        self.closed_trades: list[dict[str, Any]] = []
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None

    def _pa(self) -> dict[str, float]:
        # Always pass a map so idle cash can accrue the cash-proxy default.
        return self.pa_map

    def _build_sleeves(self) -> None:
        for spec in self.profile.sleeves:
            cap_k = self.capital * spec.weight
            l_cap = resolve_sleeve_l_cap(spec, self.profile.lev_mult)
            if spec.engine == "V4_PAAllW":
                self.sleeves[spec.key] = V4Sleeve(
                    spec.key, self.mkt, self.sig_by_ms, self._pa(), cap_k, l_cap, 0.0,
                    self.fee_rt, self.use_real_liq, self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "V4_HedgeBTC50":
                self.sleeves[spec.key] = V4Sleeve(
                    spec.key, self.mkt, self.sig_by_ms, self._pa(), cap_k, l_cap, 0.50,
                    self.fee_rt, self.use_real_liq, self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "V4_HedgeBTC75":
                self.sleeves[spec.key] = V4Sleeve(
                    spec.key, self.mkt, self.sig_by_ms, self._pa(), cap_k, l_cap, 0.75,
                    self.fee_rt, self.use_real_liq, self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "Cascade_PAAllW":
                self.sleeves[spec.key] = CascadeSleeve(
                    spec.key, self.mkt, self.casc, self._pa(), cap_k, CASCADE_DROP, CASCADE_OI_STRICT,
                    CASCADE_HOLD_BARS, l_cap, self.fee_rt, self.use_real_liq,
                    self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "BasisCarry_7D":
                self.sleeves[spec.key] = BasisCarrySleeve(
                    spec.key, self.mkt, self.bc_ind, self._pa(), cap_k, l_cap,
                    BASIS_REBAL_DAYS, BASIS_TOP_K, "dvol", self.fee_rt, self.use_real_liq,
                    self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "VRP_AltBeta_Short_3x":
                self.sleeves[spec.key] = VRPSleeve(
                    spec.key, self.mkt, self.vrp, self._pa(), cap_k, l_cap, self.fee_rt,
                    self.use_real_liq, self.adv_cap_frac, self.bar_cap_frac, aw_default=self.aw_default,
                )
            elif spec.engine == "AllWeather":
                self.sleeves[spec.key] = AllWeatherSleeve(spec.key, self._pa(), cap_k, self.aw_default)
            else:
                raise ValueError(f"Unknown engine {spec.engine}")

    def weights(self) -> dict[str, float]:
        return {s.key: s.weight for s in self.profile.sleeves}

    def open_positions(self) -> list[dict[str, Any]]:
        rows = []
        for key, slv in self.sleeves.items():
            trades = getattr(slv, "open_trades", None)
            if trades:
                for tr in trades:
                    rows.append({"sleeve": key, **{k: tr[k] for k in tr if k != "engine"}})
            legs = getattr(slv, "open_legs", None)
            if legs:
                for tr in legs.values():
                    rows.append({"sleeve": key, **tr})
        return rows

    def step_bar(self, ti: int, is_last_bar: bool = False) -> float:
        assert_paper_only()
        t_ms = int(self.mkt.times[ti])
        if self.last_bar_ms is not None and t_ms <= self.last_bar_ms:
            return self.equity_history[-1]["equity"] if self.equity_history else self.capital
        is_day_close = ((t_ms + FOUR_H_MS) % DAY_MS) == 0
        day_ts = pd.Timestamp(t_ms + FOUR_H_MS, unit="ms", tz="UTC")
        day_str = day_ts.strftime("%Y-%m-%d")
        eq_by_s = {}
        active_total = 0.0
        new_trades: list[dict[str, Any]] = []
        for k, slv in self.sleeves.items():
            before = len(slv.closed_trades)
            ek = slv.step_bar(ti, t_ms, is_last_bar, is_day_close, day_str)
            new_trades.extend(slv.closed_trades[before:])
            eq_by_s[k] = ek
            active_total += ek
        if (is_day_close or is_last_bar) and self.vault_eq > 0.0:
            r = float(self.pa_map.get(day_str, self.aw_default))
            self.vault_eq += self.vault_eq * r
        total_close = active_total + self.vault_eq
        if (is_day_close or is_last_bar) and self.profile.vault_frac > 0.0:
            if total_close > self.total_hwm:
                self.pending_sweep += self.profile.vault_frac * (total_close - self.total_hwm)
                self.total_hwm = total_close
            if self.pending_sweep > 1e-6:
                avail_fc = sum(max(0.0, slv.free_cash) for slv in self.sleeves.values())
                if avail_fc > 1e-6:
                    sweep = min(self.pending_sweep, avail_fc)
                    for k, slv in self.sleeves.items():
                        take = sweep * (max(0.0, slv.free_cash) / avail_fc)
                        slv.free_cash -= take
                        eq_by_s[k] -= take
                    self.vault_eq += sweep
                    self.pending_sweep -= sweep
                    active_total -= sweep
        if is_day_close and (not is_last_bar) and len(self.sleeves) > 1 and active_total > 1e-6:
            is_month_end = (day_ts + pd.Timedelta(days=1)).month != day_ts.month
            if is_month_end:
                weights = self.weights()
                pool = 0.0
                deficits = {}
                for k, slv in self.sleeves.items():
                    target_k = weights[k] * active_total
                    diff = eq_by_s[k] - target_k
                    if diff > 1e-6:
                        give = min(diff, max(0.0, slv.free_cash))
                        slv.free_cash -= give
                        eq_by_s[k] -= give
                        pool += give
                    elif diff < -1e-6:
                        deficits[k] = -diff
                tot_def = sum(deficits.values())
                if pool > 1e-6 and tot_def > 1e-6:
                    for k, d_amt in deficits.items():
                        rcv = pool * (d_amt / tot_def)
                        self.sleeves[k].free_cash += rcv
                        eq_by_s[k] += rcv
        equity = active_total + self.vault_eq
        self.last_bar_ms = t_ms
        self._stamp_open_times(t_ms)
        self.closed_trades.extend(new_trades)
        self.equity_history.append(
            {
                "ts": day_ts.isoformat(),
                "t_ms": t_ms,
                "equity": equity,
                "sleeves": eq_by_s,
                "mode": PAPER_TRADING_LABEL,
            }
        )
        return equity

    def step_new_bars(self, catch_up: bool = True) -> list[dict[str, Any]]:
        stepped = []
        start = 0
        if self.last_bar_ms is not None:
            matches = [i for i, t in enumerate(self.mkt.times) if int(t) > self.last_bar_ms]
            start = matches[0] if matches else self.mkt.n_t
        elif not catch_up:
            start = max(0, self.mkt.n_t - 1)
        for ti in range(start, self.mkt.n_t):
            eq = self.step_bar(ti, is_last_bar=False)
            stepped.append({"ti": ti, "t_ms": int(self.mkt.times[ti]), "equity": eq})
        return stepped

    def _iso_from_ms(self, ms: int) -> str:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def _iter_open_trades(self):
        for slv in self.sleeves.values():
            trades = getattr(slv, "open_trades", None)
            if trades:
                for tr in trades:
                    yield tr
            legs = getattr(slv, "open_legs", None)
            if legs:
                for tr in legs.values():
                    yield tr

    def _stamp_open_times(self, t_ms: int) -> None:
        for tr in self._iter_open_trades():
            if tr.get("opened_utc"):
                continue
            held = int(tr.get("bars_held") or 0)
            opened_ms = int(t_ms) - max(held - 1, 0) * FOUR_H_MS
            tr["opened_ms"] = opened_ms
            tr["opened_utc"] = self._iso_from_ms(opened_ms)

    def to_state(self) -> dict[str, Any]:
        if self.last_bar_ms is not None:
            self._stamp_open_times(int(self.last_bar_ms))
        return {
            "mode": PAPER_TRADING_LABEL,
            "paper_only": True,
            "profile": self.profile.name,
            "initial_capital": self.capital,
            "last_bar_ms": self.last_bar_ms,
            "vault_eq": self.vault_eq,
            "total_hwm": self.total_hwm,
            "pending_sweep": self.pending_sweep,
            "sleeves": {k: slv.to_state() for k, slv in self.sleeves.items()},
            "equity_history": self.equity_history,
            "closed_trades": self.closed_trades,
            "open_positions": self.open_positions(),
            "fee_rt": self.fee_rt,
        }

    def load_state(self, state: dict[str, Any]) -> None:
        if state.get("profile") != self.profile.name:
            raise ValueError("State profile does not match requested profile")
        self.last_bar_ms = state.get("last_bar_ms")
        self.vault_eq = float(state.get("vault_eq", 0.0))
        self.total_hwm = float(state.get("total_hwm", self.capital))
        self.pending_sweep = float(state.get("pending_sweep", 0.0))
        self.equity_history = list(state.get("equity_history") or [])
        self.closed_trades = list(state.get("closed_trades") or [])
        for k, slv in self.sleeves.items():
            if k in (state.get("sleeves") or {}):
                slv.load_state(state["sleeves"][k])
                slv.closed_trades = []
        if self.last_bar_ms is not None:
            self._stamp_open_times(int(self.last_bar_ms))


def build_portfolio_from_config(mkt: MarketData, cfg, sig_by_ms: dict | None = None) -> PaperPortfolio:
    profile = get_profile(cfg.profile)
    pa_map = {}
    if cfg.pa_map_csv:
        from superfusion.engines.all_weather import AllWeatherBook

        pa_map = AllWeatherBook.from_csv(cfg.pa_map_csv, cfg.all_weather_daily_return).as_map()
    return PaperPortfolio(
        mkt=mkt,
        profile=profile,
        capital=cfg.capital_eur,
        fee_rt=cfg.fee_rt,
        use_real_liq=cfg.use_capacity_caps,
        adv_cap_frac=cfg.adv_cap_frac,
        bar_cap_frac=cfg.bar_cap_frac,
        pa_map=pa_map,
        aw_default=cfg.all_weather_daily_return,
        sig_by_ms=sig_by_ms,
        prediction_parquet=cfg.prediction_parquet,
        model_path=str(cfg.model_path),
        train_if_missing=cfg.train_if_missing,
        cache_dir=cfg.cache_dir,
    )
