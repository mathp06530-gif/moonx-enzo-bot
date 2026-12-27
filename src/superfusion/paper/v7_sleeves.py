"""V7 NewList, E4 Dispersion, and E1 PremDisloc PAPER TRADING sleeves."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from superfusion.constants import LIQ_EQUITY_FRAC, MIN_ADV_USD, NL_SL_SCALE
from superfusion.data.market import MarketData
from superfusion.paper.impact import calc_impact_leg, capacity_cap_eur
from superfusion.paper.leakfree import causal_conv_mult, qvol_lag1
from superfusion.paper.risk import check_stop_and_liq, time_exit_pnl
from superfusion.safety import assert_paper_only


def _finite_or(value: float, fallback: float) -> float:
    return float(value) if np.isfinite(value) else float(fallback)


class _SingleLegV7Sleeve:
    def __init__(
        self,
        name: str,
        mkt: MarketData,
        extra: dict[str, np.ndarray],
        pa_map: dict[str, float] | None,
        initial_capital: float,
        lev: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        max_slots: int,
        max_bars: int,
        conv_mode: bool = False,
        be_mode: bool = False,
        aw_default: float = 0.0,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.extra = extra
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.lev = float(lev)
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.max_slots = int(max_slots)
        self.max_bars = int(max_bars)
        self.slot_alloc = 1.0 / float(max_slots)
        self.conv_mode = bool(conv_mode)
        self.be_mode = bool(be_mode)
        self.seen_scores: list[float] = []
        self.free_cash = float(initial_capital)
        self.open_trades: list[dict[str, Any]] = []
        self.closed_trades: list[dict[str, Any]] = []
        self.n_adv_capped = 0
        self.n_liq = 0
        self.total_impact_cost = 0.0
        self.qvol = qvol_lag1(mkt)

    def _aw(self, day_str: str) -> float:
        if self.pa_map is None:
            return 0.0
        return float(self.pa_map.get(day_str, self.aw_default))

    def _impact(self, notional: float, ti: int, si: int, atr: float) -> float:
        if not self.use_real_liq:
            return 0.0
        return calc_impact_leg(notional, self.qvol[ti, si], self.mkt.sigma4h[ti, si], atr)

    def _open_mtm(self, ti: int, use_open: bool) -> float:
        prices = self.mkt.open if use_open else self.mkt.close
        mtm = 0.0
        for tr in self.open_trades:
            px = _finite_or(prices[ti, tr["si"]], tr["last_px"])
            u = tr["notional"] * tr["dir"] * (px / tr["entry_px"] - 1.0)
            mtm += max(0.0, tr["margin"] - tr["efee"] + tr["fund"] + u)
        return mtm

    def _candidates(self, ti: int) -> list[tuple[int, int, float, float]]:
        raise NotImplementedError

    def _early_exit(self, tr: dict[str, Any], ti: int) -> bool:
        return False

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = self.mkt.open, self.mkt.high, self.mkt.low, self.mkt.close, self.mkt.fund
        if not is_last_bar and ti >= 2 and len(self.open_trades) < self.max_slots and self.free_cash > 0.0:
            open_mtm = self._open_mtm(ti, use_open=True)
            tot_eq = self.free_cash + open_mtm
            open_syms = {tr["si"] for tr in self.open_trades}
            bar_scores: list[float] = []
            for si, direction, sl_pct, score in self._candidates(ti):
                bar_scores.append(float(score))
                if len(self.open_trades) >= self.max_slots or si in open_syms:
                    continue
                entry_px = float(opens[ti, si])
                if not np.isfinite(entry_px) or entry_px <= 0.0:
                    continue
                adv_val = float(self.mkt.adv30[ti - 1, si])
                if not np.isfinite(adv_val) or adv_val < MIN_ADV_USD:
                    continue
                conv_m = causal_conv_mult(self.seen_scores, float(score)) if self.conv_mode else 1.0
                eff_alloc = min(0.50, self.slot_alloc * conv_m)
                margin = min(self.free_cash, tot_eq * eff_alloc)
                if margin < 0.01:
                    break
                lev_eff = min(self.lev, 0.80 / max(sl_pct, 0.05))
                notional = margin * lev_eff
                atr_p = float(self.extra["atr14"][ti - 1, si]) if np.isfinite(self.extra["atr14"][ti - 1, si]) else 0.03
                imp = 0.0
                if self.use_real_liq:
                    cap_eur = capacity_cap_eur(adv_val, float(self.qvol[ti, si]), self.adv_cap_frac, self.bar_cap_frac)
                    if cap_eur < notional:
                        self.n_adv_capped += 1
                        if cap_eur <= 10.0:
                            continue
                        scale = cap_eur / notional
                        margin *= scale
                        notional = margin * lev_eff
                    imp = self._impact(notional, ti, si, atr_p)
                efee = notional * (self.half_fee + imp)
                self.total_impact_cost += notional * imp
                stop_px = entry_px * (1.0 - sl_pct) if direction == 1 else entry_px * (1.0 + sl_pct)
                self.free_cash -= margin
                open_syms.add(si)
                self.open_trades.append(
                    {
                        "si": si,
                        "sym": self.mkt.symbols[si],
                        "dir": direction,
                        "entry_px": entry_px,
                        "last_px": entry_px,
                        "atr_p": atr_p,
                        "atr_pct": atr_p,
                        "best_fav": 0.0,
                        "margin": margin,
                        "notional": notional,
                        "efee": efee,
                        "entry_fee": efee,
                        "fund": 0.0,
                        "funding_pnl": 0.0,
                        "stop_px": stop_px,
                        "bars_held": 0,
                        "max_bars": self.max_bars,
                        "lev": lev_eff,
                        "engine": self.name,
                    }
                )
            self.seen_scores.extend(bar_scores)

        still_open = []
        for tr in self.open_trades:
            si = tr["si"]
            d = int(tr["dir"])
            op = _finite_or(opens[ti, si], tr["last_px"])
            hi = _finite_or(highs[ti, si], op)
            lo = _finite_or(lows[ti, si], op)
            cl = closes[ti, si]
            if not np.isfinite(cl):
                cl = tr["last_px"]
            else:
                tr["last_px"] = float(cl)
            closed = False
            reason = ""
            net_pnl = 0.0
            if tr["bars_held"] >= 1 and self._early_exit(tr, ti):
                net_pnl = time_exit_pnl(
                    direction=d,
                    entry_px=tr["entry_px"],
                    close_px=op,
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["efee"],
                    funding_pnl=tr["fund"],
                    half_fee=self.half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_p"]),
                )
                closed = True
                reason = "SIGNAL"
            else:
                fr = float(funds[ti, si]) if np.isfinite(funds[ti, si]) else 0.0
                tr["fund"] += -d * tr["notional"] * fr
                tr["funding_pnl"] = tr["fund"]
                closed, reason, net_pnl = check_stop_and_liq(
                    direction=d,
                    entry_px=tr["entry_px"],
                    stop_px=tr["stop_px"],
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["efee"],
                    funding_pnl=tr["fund"],
                    open_px=op,
                    high_px=hi,
                    low_px=lo,
                    half_fee=self.half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_p"]),
                )
                tr["bars_held"] += 1
                if not closed and (tr["bars_held"] >= tr["max_bars"] or is_last_bar):
                    net_pnl = time_exit_pnl(
                        direction=d,
                        entry_px=tr["entry_px"],
                        close_px=float(cl),
                        margin=tr["margin"],
                        notional=tr["notional"],
                        entry_fee=tr["efee"],
                        funding_pnl=tr["fund"],
                        half_fee=self.half_fee,
                        impact_exit=self._impact(tr["notional"], ti, si, tr["atr_p"]),
                    )
                    closed = True
                    reason = "TIME" if tr["bars_held"] >= tr["max_bars"] else "EOD"
            if closed:
                if reason == "LIQ":
                    self.n_liq += 1
                self.free_cash += tr["margin"] + net_pnl
                self.closed_trades.append(
                    {
                        "engine": self.name,
                        "sym": tr["sym"],
                        "dir": d,
                        "is_pair": False,
                        "lev": tr["lev"],
                        "bars_held": tr["bars_held"],
                        "ret_on_margin": net_pnl / max(tr["margin"], 1e-9),
                        "net_pnl": net_pnl,
                        "exit_reason": reason,
                        "t_ms": t_ms,
                    }
                )
            else:
                if self.be_mode:
                    fav = d * (float(cl) / tr["entry_px"] - 1.0)
                    tr["best_fav"] = max(float(tr.get("best_fav") or 0.0), fav)
                    if tr["best_fav"] >= 2.0 * tr["atr_p"]:
                        new_stop = tr["entry_px"] * (1.0 - 0.004 * d)
                        tr["stop_px"] = max(tr["stop_px"], new_stop) if d == 1 else min(tr["stop_px"], new_stop)
                still_open.append(tr)
        self.open_trades = still_open
        if (is_day_close or is_last_bar) and self.pa_map is not None and self.free_cash > 0.0:
            self.free_cash += self.free_cash * self._aw(day_str)
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def to_state(self) -> dict[str, Any]:
        return {
            "free_cash": self.free_cash,
            "open_trades": self.open_trades,
            "seen_scores": self.seen_scores[-500:],
            "n_adv_capped": self.n_adv_capped,
            "n_liq": self.n_liq,
            "total_impact_cost": self.total_impact_cost,
            "last_rebal_ti": getattr(self, "last_rebal_ti", -999),
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_trades = list(state.get("open_trades") or [])
        self.seen_scores = list(state.get("seen_scores") or [])
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.n_liq = int(state.get("n_liq", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))
        if hasattr(self, "last_rebal_ti"):
            self.last_rebal_ti = int(state.get("last_rebal_ti", -999))


class E4DispersionSleeve(_SingleLegV7Sleeve):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, max_slots=6, max_bars=42, **kwargs)
        self.last_rebal_ti = -999

    def _candidates(self, ti: int) -> list[tuple[int, int, float, float]]:
        if self.open_trades or (ti - self.last_rebal_ti) < 42:
            return []
        disp = self.extra["disp"][ti - 1]
        dmed = self.extra["disp_med60"][ti - 1]
        if not (np.isfinite(disp) and np.isfinite(dmed) and disp > dmed):
            return []
        r7 = self.extra["ret_7d"][ti - 1]
        v7 = self.extra["vol_7d"][ti - 1]
        q24 = self.extra["qv_24h"][ti - 1]
        q30 = self.extra["qv_30d_day"][ti - 1]
        adv = self.mkt.adv30[ti - 1]
        valid, sharpes, vol_ratios = [], [], []
        for si in range(len(r7)):
            if (
                np.isfinite(r7[si])
                and np.isfinite(v7[si])
                and v7[si] > 1e-6
                and np.isfinite(q24[si])
                and np.isfinite(q30[si])
                and q24[si] > 0
                and q30[si] > 0
                and np.isfinite(adv[si])
                and adv[si] >= MIN_ADV_USD
            ):
                valid.append(si)
                sharpes.append(r7[si] / v7[si])
                vol_ratios.append(math.log(q24[si] / q30[si]))
        if len(valid) < 10:
            return []
        sh = np.asarray(sharpes, dtype=np.float64)
        vr = np.asarray(vol_ratios, dtype=np.float64)
        sh_z = (sh - sh.mean()) / max(float(sh.std()), 1e-9)
        vr_z = (vr - vr.mean()) / max(float(vr.std()), 1e-9)
        comp = sh_z + 0.5 * vr_z
        order = np.argsort(comp)
        shorts = [(valid[i], -1, 0.20, float(abs(comp[i]))) for i in order[:3]]
        longs = [(valid[i], 1, 0.20, float(abs(comp[i]))) for i in order[-3:][::-1]]
        self.last_rebal_ti = ti
        out: list[tuple[int, int, float, float]] = []
        for long_c, short_c in zip(longs, shorts, strict=True):
            out.append(long_c)
            out.append(short_c)
        return out


class E1PremDislocSleeve(_SingleLegV7Sleeve):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, max_slots=4, max_bars=18, **kwargs)

    def _candidates(self, ti: int) -> list[tuple[int, int, float, float]]:
        pz = self.extra["prem_z"][ti - 1]
        pc = self.extra["prem_close"][ti - 1]
        atr = self.extra["atr14"][ti - 1]
        adv = self.mkt.adv30[ti - 1]
        scored = []
        for si in range(len(pz)):
            if not (np.isfinite(pz[si]) and np.isfinite(pc[si]) and np.isfinite(adv[si]) and adv[si] >= MIN_ADV_USD):
                continue
            sl = float(np.clip(4.0 * (atr[si] if np.isfinite(atr[si]) else 0.03), 0.10, 0.22))
            if pz[si] < -2.5 and pc[si] < -0.0025:
                scored.append((abs(float(pz[si])), si, 1, sl))
            elif pz[si] > 2.5 and pc[si] > 0.0025:
                scored.append((abs(float(pz[si])), si, -1, sl))
        scored.sort(reverse=True)
        return [(si, d, sl, float(sc)) for sc, si, d, sl in scored]

    def _early_exit(self, tr: dict[str, Any], ti: int) -> bool:
        pz = self.extra["prem_z"][ti - 1, tr["si"]]
        if not np.isfinite(pz):
            return False
        if tr["dir"] == 1 and pz >= 0.0:
            return True
        if tr["dir"] == -1 and pz <= 0.0:
            return True
        return False


class NewListSleeve:
    """Causal 14D short of newly listed perps, 24h delay, funding gate, NL SL x0.8."""

    def __init__(
        self,
        name: str,
        mkt: MarketData,
        extra: dict[str, np.ndarray],
        pa_map: dict[str, float] | None,
        initial_capital: float,
        lev: float,
        sl_pct: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        aw_default: float = 0.0,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.extra = extra
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.lev = float(lev)
        self.sl_pct = float(sl_pct) * float(NL_SL_SCALE)
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.max_pos = 4.0
        self.hold_bars = 84
        self.entry_delay_bars = 6
        self.free_cash = float(initial_capital)
        self.open_trades: list[dict[str, Any]] = []
        self.closed_trades: list[dict[str, Any]] = []
        self.n_adv_capped = 0
        self.n_liq = 0
        self.total_impact_cost = 0.0
        self.qvol = qvol_lag1(mkt)
        self._entered: set[int] = set()

    def _aw(self, day_str: str) -> float:
        if self.pa_map is None:
            return 0.0
        return float(self.pa_map.get(day_str, self.aw_default))

    def _impact(self, notional: float, ti: int, si: int, atr: float) -> float:
        if not self.use_real_liq:
            return 0.0
        return calc_impact_leg(notional, self.qvol[ti, si], self.mkt.sigma4h[ti, si], atr)

    def _open_mtm(self, ti: int, use_open: bool) -> float:
        prices = self.mkt.open if use_open else self.mkt.close
        mtm = 0.0
        for tr in self.open_trades:
            px = _finite_or(prices[ti, tr["si"]], tr["last_px"])
            u = tr["notional"] * -1.0 * (px / tr["entry_px"] - 1.0)
            mtm += max(0.0, tr["margin"] - tr["entry_fee"] + tr["funding_pnl"] + u)
        return mtm

    def _listing_candidates(self, ti: int) -> list[int]:
        first_ti = self.extra["first_ti"]
        out = []
        for si, first in enumerate(first_ti):
            first_i = int(first)
            if first_i < 0 or si in self._entered:
                continue
            if ti != first_i + self.entry_delay_bars:
                continue
            # Skip names that were already listed at the start of the loaded window.
            if first_i == 0:
                continue
            out.append(si)
        return out

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = self.mkt.open, self.mkt.high, self.mkt.low, self.mkt.close, self.mkt.fund
        still_open = []
        for tr in self.open_trades:
            si = tr["si"]
            op = _finite_or(opens[ti, si], tr["last_px"])
            hi = _finite_or(highs[ti, si], op)
            lo = _finite_or(lows[ti, si], op)
            cl = closes[ti, si]
            if not np.isfinite(cl):
                cl = tr["last_px"]
            else:
                tr["last_px"] = float(cl)
            fr = float(funds[ti, si]) if np.isfinite(funds[ti, si]) else 0.0
            tr["funding_pnl"] += tr["notional"] * fr
            closed, reason, net_pnl = check_stop_and_liq(
                direction=-1,
                entry_px=tr["entry_px"],
                stop_px=tr["stop_px"],
                margin=tr["margin"],
                notional=tr["notional"],
                entry_fee=tr["entry_fee"],
                funding_pnl=tr["funding_pnl"],
                open_px=op,
                high_px=hi,
                low_px=lo,
                half_fee=self.half_fee,
                impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
            )
            tr["bars_held"] += 1
            if not closed:
                tr["fund_8h_buf"] += fr
                tr["fund_8h_bars"] += 1
                if tr["fund_8h_bars"] == 2:
                    tr["consec_neg_8h"] = tr["consec_neg_8h"] + 1 if tr["fund_8h_buf"] < -0.0010 else 0
                    tr["fund_8h_buf"] = 0.0
                    tr["fund_8h_bars"] = 0
                    if tr["consec_neg_8h"] >= 3:
                        tr["exit_next_open"] = True
            if not closed and tr.get("exit_next_open"):
                net_pnl = time_exit_pnl(
                    direction=-1,
                    entry_px=tr["entry_px"],
                    close_px=op,
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["entry_fee"],
                    funding_pnl=tr["funding_pnl"],
                    half_fee=self.half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
                )
                closed = True
                reason = "FUND"
            if not closed and (tr["bars_held"] >= self.hold_bars or is_last_bar):
                net_pnl = time_exit_pnl(
                    direction=-1,
                    entry_px=tr["entry_px"],
                    close_px=float(cl),
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["entry_fee"],
                    funding_pnl=tr["funding_pnl"],
                    half_fee=self.half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
                )
                closed = True
                reason = "TIME" if tr["bars_held"] >= self.hold_bars else "EOD"
            if closed:
                if reason == "LIQ":
                    self.n_liq += 1
                self.free_cash += tr["margin"] + net_pnl
                self.closed_trades.append(
                    {
                        "engine": self.name,
                        "sym": tr["sym"],
                        "dir": -1,
                        "is_pair": False,
                        "lev": tr["lev"],
                        "bars_held": tr["bars_held"],
                        "ret_on_margin": net_pnl / max(tr["margin"], 1e-9),
                        "net_pnl": net_pnl,
                        "exit_reason": reason,
                        "t_ms": t_ms,
                    }
                )
            else:
                still_open.append(tr)
        self.open_trades = still_open

        if not is_last_bar and ti >= 1:
            curr_eq = self.free_cash + self._open_mtm(ti, use_open=True)
            for si in self._listing_candidates(ti):
                if len(self.open_trades) >= int(self.max_pos):
                    break
                init_24h = float(np.nansum(self.qvol[max(0, ti - 6) : ti, si]))
                if init_24h < MIN_ADV_USD:
                    continue
                prior_fund = float(funds[ti - 1, si]) if np.isfinite(funds[ti - 1, si]) else 0.0
                if prior_fund < -0.0005:
                    continue
                if self.free_cash < 0.02 * max(curr_eq, 1e-9):
                    break
                entry_px = float(opens[ti, si])
                if not np.isfinite(entry_px) or entry_px <= 0.0:
                    continue
                slot = min(0.50, 1.0 / max(self.max_pos, 1.0))
                margin = min(self.free_cash, curr_eq * slot)
                notional = margin * self.lev
                atr_p = float(self.extra["atr14"][ti - 1, si]) if np.isfinite(self.extra["atr14"][ti - 1, si]) else 0.05
                atr_p = float(np.clip(atr_p, 0.02, 0.15))
                imp = 0.0
                if self.use_real_liq:
                    cap_eur = capacity_cap_eur(
                        float(self.mkt.adv30[ti - 1, si]) if np.isfinite(self.mkt.adv30[ti - 1, si]) else init_24h,
                        float(self.qvol[ti, si]),
                        self.adv_cap_frac,
                        self.bar_cap_frac,
                    )
                    if cap_eur < notional:
                        self.n_adv_capped += 1
                        if cap_eur <= 10.0:
                            continue
                        scale = cap_eur / notional
                        margin *= scale
                        notional = margin * self.lev
                    imp = self._impact(notional, ti, si, atr_p)
                entry_fee = notional * (self.half_fee + imp)
                self.total_impact_cost += notional * imp
                self.free_cash -= margin
                self._entered.add(si)
                self.open_trades.append(
                    {
                        "si": si,
                        "sym": self.mkt.symbols[si],
                        "dir": -1,
                        "entry_px": entry_px,
                        "last_px": entry_px,
                        "atr_pct": atr_p,
                        "margin": margin,
                        "notional": notional,
                        "entry_fee": entry_fee,
                        "funding_pnl": 0.0,
                        "stop_px": entry_px * (1.0 + self.sl_pct),
                        "bars_held": 0,
                        "lev": self.lev,
                        "engine": self.name,
                        "fund_8h_buf": 0.0,
                        "fund_8h_bars": 0,
                        "consec_neg_8h": 0,
                        "exit_next_open": False,
                    }
                )

        if (is_day_close or is_last_bar) and self.pa_map is not None and self.free_cash > 0.0:
            self.free_cash += self.free_cash * self._aw(day_str)
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def to_state(self) -> dict[str, Any]:
        return {
            "free_cash": self.free_cash,
            "open_trades": self.open_trades,
            "entered": sorted(self._entered),
            "n_adv_capped": self.n_adv_capped,
            "n_liq": self.n_liq,
            "total_impact_cost": self.total_impact_cost,
            "sl_pct": self.sl_pct,
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_trades = list(state.get("open_trades") or [])
        self._entered = set(int(x) for x in (state.get("entered") or []))
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.n_liq = int(state.get("n_liq", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))
        if "sl_pct" in state:
            self.sl_pct = float(state["sl_pct"])


# Keep liquidation constant referenced for parity with the V7 research sleeves.
_ = LIQ_EQUITY_FRAC
