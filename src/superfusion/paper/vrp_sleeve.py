"""PAPER TRADING sleeve for VRP_AltBeta_Short_3x."""

from __future__ import annotations

from typing import Any

import numpy as np

from superfusion.constants import MIN_ADV_USD, VRP_HOLD_BARS, VRP_MAX_SLOTS, VRP_SLOT_ALLOC
from superfusion.data.market import MarketData
from superfusion.engines.vrp_altbeta import vrp_short_candidates
from superfusion.paper.impact import calc_impact_leg, capacity_cap_eur
from superfusion.paper.leakfree import causal_conv_mult, qvol_lag1
from superfusion.paper.risk import check_stop_and_liq, resolve_vrp_sl_lev, time_exit_pnl
from superfusion.safety import assert_paper_only


def _finite_or(value: float, fallback: float) -> float:
    return float(value) if np.isfinite(value) else float(fallback)


class VRPSleeve:
    def __init__(
        self,
        name: str,
        mkt: MarketData,
        vrp: dict[str, np.ndarray],
        pa_map: dict[str, float] | None,
        initial_capital: float,
        l_cap: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        min_adv_usd: float = MIN_ADV_USD,
        aw_default: float = 0.0,
        conv_mode: bool = False,
        be_mode: bool = False,
        use_qvol_lag1: bool = False,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.vrp = vrp
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.l_cap = float(l_cap)
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.min_adv_usd = float(min_adv_usd)
        self.btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
        self.max_slots = VRP_MAX_SLOTS
        self.slot_alloc = VRP_SLOT_ALLOC
        self.hold_bars = VRP_HOLD_BARS
        self.conv_mode = bool(conv_mode)
        self.be_mode = bool(be_mode)
        self.seen_scores: list[float] = []
        self.qvol = qvol_lag1(mkt) if use_qvol_lag1 else mkt.qvol
        self.free_cash = float(initial_capital)
        self.open_trades: list[dict[str, Any]] = []
        self.closed_trades: list[dict[str, Any]] = []
        self.n_adv_capped = 0
        self.total_impact_cost = 0.0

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
            px1 = _finite_or(prices[ti, tr["si"]], tr["last_px"])
            px2 = _finite_or(prices[ti, self.btc_si], tr["btc_last_px"])
            u1 = tr["notional_1"] * tr["dir"] * (px1 / tr["entry_px"] - 1.0)
            u2 = tr["notional_2"] * tr["btc_dir"] * (px2 / tr["btc_entry_px"] - 1.0)
            mtm += max(0.0, tr["margin_1"] - tr["efee_1"] + tr["fund_1"] + u1)
            mtm += max(0.0, tr["margin_2"] - tr["efee_2"] + tr["fund_2"] + u2)
        return mtm

    def equity(self, ti: int) -> float:
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = (
            self.mkt.open,
            self.mkt.high,
            self.mkt.low,
            self.mkt.close,
            self.mkt.fund,
        )
        half_fee = self.half_fee
        active_mtm_open = self.free_cash + self._open_mtm(ti, use_open=True)
        open_syms = {tr["si"] for tr in self.open_trades}

        if ti > 0 and len(self.open_trades) < self.max_slots and active_mtm_open > 0.01:
            sig_ti = ti - 1
            for si in vrp_short_candidates(self.mkt, self.vrp, sig_ti, min_adv_usd=self.min_adv_usd):
                if len(self.open_trades) >= self.max_slots:
                    break
                if si in open_syms:
                    continue
                entry_px = opens[ti, si]
                btc_entry_px = opens[ti, self.btc_si]
                if not np.isfinite(entry_px) or entry_px <= 0.0:
                    continue
                if not np.isfinite(btc_entry_px) or btc_entry_px <= 0.0:
                    continue
                if self.use_real_liq:
                    adv_s = self.mkt.adv30[sig_ti, si]
                    if not np.isfinite(adv_s) or adv_s < self.min_adv_usd:
                        continue
                atr_p = float(self.vrp["atr_pct"][sig_ti, si]) if np.isfinite(self.vrp["atr_pct"][sig_ti, si]) else 0.04
                btc_atr = (
                    float(self.vrp["atr_pct"][sig_ti, self.btc_si])
                    if np.isfinite(self.vrp["atr_pct"][sig_ti, self.btc_si])
                    else 0.03
                )
                sl_pct, sl2, lev, lev2 = resolve_vrp_sl_lev(self.l_cap, atr_p, btc_atr)
                v14 = float(self.vrp["vrp_14d"][sig_ti]) if "vrp_14d" in self.vrp else 0.0
                beta = (
                    float(self.vrp["beta_30d"][sig_ti, si])
                    if "beta_30d" in self.vrp and np.isfinite(self.vrp["beta_30d"][sig_ti, si])
                    else 1.0
                )
                score = (v14 if np.isfinite(v14) else 0.0) * max(beta, 0.1)
                conv_m = causal_conv_mult(self.seen_scores, score) if self.conv_mode else 1.0
                target_margin = min(min(0.65, self.slot_alloc * conv_m) * active_mtm_open, self.free_cash)
                self.seen_scores.append(score)
                if target_margin < 0.01:
                    break
                m1 = m2 = 0.5 * target_margin
                n1 = m1 * lev
                n2 = m2 * lev2
                if self.use_real_liq:
                    cap1 = capacity_cap_eur(
                        self.mkt.adv30[sig_ti, si],
                        self.qvol[ti, si],
                        self.adv_cap_frac,
                        self.bar_cap_frac,
                    )
                    cap2 = capacity_cap_eur(
                        self.mkt.adv30[sig_ti, self.btc_si],
                        self.qvol[ti, self.btc_si],
                        self.adv_cap_frac,
                        self.bar_cap_frac,
                    )
                    scale = 1.0
                    if n1 > cap1 > 0:
                        scale = min(scale, cap1 / n1)
                    if n2 > cap2 > 0:
                        scale = min(scale, cap2 / n2)
                    if scale < 1.0:
                        n1 *= scale
                        n2 *= scale
                        m1 = n1 / lev
                        m2 = n2 / lev2
                        self.n_adv_capped += 1
                    if m1 + m2 < 0.01:
                        continue
                    imp1 = self._impact(n1, ti, si, atr_p)
                    imp2 = self._impact(n2, ti, self.btc_si, btc_atr)
                else:
                    imp1 = imp2 = 0.0
                efee1 = n1 * (half_fee + imp1)
                efee2 = n2 * (half_fee + imp2)
                self.total_impact_cost += n1 * imp1 + n2 * imp2
                margin = m1 + m2
                self.free_cash -= margin
                open_syms.add(si)
                self.open_trades.append(
                    {
                        "is_pair": True,
                        "si": si,
                        "sym": self.mkt.symbols[si],
                        "dir": -1,
                        "btc_dir": 1,
                        "entry_px": float(entry_px),
                        "last_px": float(entry_px),
                        "btc_entry_px": float(btc_entry_px),
                        "btc_last_px": float(btc_entry_px),
                        "atr_pct": atr_p,
                        "btc_atr_pct": btc_atr,
                        "lev": (n1 + n2) / max(margin, 1e-9),
                        "margin": margin,
                        "margin_1": m1,
                        "margin_2": m2,
                        "notional_1": n1,
                        "notional_2": n2,
                        "efee_1": efee1,
                        "efee_2": efee2,
                        "fund_1": 0.0,
                        "fund_2": 0.0,
                        "stop_px1": float(entry_px) * (1.0 + sl_pct),
                        "stop_px2": float(btc_entry_px) * (1.0 - sl2),
                        "bars_held": 0,
                        "max_bars": self.hold_bars,
                        "engine": self.name,
                    }
                )

        still_open = []
        for tr in self.open_trades:
            tr["bars_held"] += 1
            si = tr["si"]
            o1 = _finite_or(opens[ti, si], tr["last_px"])
            h1 = _finite_or(highs[ti, si], tr["last_px"])
            l1 = _finite_or(lows[ti, si], tr["last_px"])
            c1 = closes[ti, si]
            if not np.isfinite(c1):
                o1 = h1 = l1 = c1 = tr["last_px"]
            else:
                tr["last_px"] = float(c1)
            o2 = _finite_or(opens[ti, self.btc_si], tr["btc_last_px"])
            h2 = _finite_or(highs[ti, self.btc_si], tr["btc_last_px"])
            l2 = _finite_or(lows[ti, self.btc_si], tr["btc_last_px"])
            c2 = closes[ti, self.btc_si]
            if not np.isfinite(c2):
                o2 = h2 = l2 = c2 = tr["btc_last_px"]
            else:
                tr["btc_last_px"] = float(c2)
            fr1, fr2 = funds[ti, si], funds[ti, self.btc_si]
            if fr1 != 0.0 and np.isfinite(fr1):
                tr["fund_1"] += -tr["dir"] * tr["notional_1"] * fr1
            if fr2 != 0.0 and np.isfinite(fr2):
                tr["fund_2"] += -tr["btc_dir"] * tr["notional_2"] * fr2
            closed1, reason1, pnl1 = check_stop_and_liq(
                direction=tr["dir"],
                entry_px=tr["entry_px"],
                stop_px=tr["stop_px1"],
                margin=tr["margin_1"],
                notional=tr["notional_1"],
                entry_fee=tr["efee_1"],
                funding_pnl=tr["fund_1"],
                open_px=o1,
                high_px=h1,
                low_px=l1,
                half_fee=half_fee,
                impact_exit=self._impact(tr["notional_1"], ti, si, tr["atr_pct"]),
            )
            closed2, reason2, pnl2 = check_stop_and_liq(
                direction=tr["btc_dir"],
                entry_px=tr["btc_entry_px"],
                stop_px=tr["stop_px2"],
                margin=tr["margin_2"],
                notional=tr["notional_2"],
                entry_fee=tr["efee_2"],
                funding_pnl=tr["fund_2"],
                open_px=o2,
                high_px=h2,
                low_px=l2,
                half_fee=half_fee,
                impact_exit=self._impact(tr["notional_2"], ti, self.btc_si, tr["btc_atr_pct"]),
            )
            closed_now = closed1 or closed2
            exit_reason = ""
            if closed_now:
                if not closed1:
                    pnl1 = time_exit_pnl(
                        direction=tr["dir"],
                        entry_px=tr["entry_px"],
                        close_px=c1,
                        margin=tr["margin_1"],
                        notional=tr["notional_1"],
                        entry_fee=tr["efee_1"],
                        funding_pnl=tr["fund_1"],
                        half_fee=half_fee,
                        impact_exit=self._impact(tr["notional_1"], ti, si, tr["atr_pct"]),
                    )
                if not closed2:
                    pnl2 = time_exit_pnl(
                        direction=tr["btc_dir"],
                        entry_px=tr["btc_entry_px"],
                        close_px=c2,
                        margin=tr["margin_2"],
                        notional=tr["notional_2"],
                        entry_fee=tr["efee_2"],
                        funding_pnl=tr["fund_2"],
                        half_fee=half_fee,
                        impact_exit=self._impact(tr["notional_2"], ti, self.btc_si, tr["btc_atr_pct"]),
                    )
                exit_reason = "LIQ" if (reason1 == "LIQ" or reason2 == "LIQ") else "SL"
            elif tr["bars_held"] >= tr["max_bars"] or is_last_bar:
                pnl1 = time_exit_pnl(
                    direction=tr["dir"],
                    entry_px=tr["entry_px"],
                    close_px=c1,
                    margin=tr["margin_1"],
                    notional=tr["notional_1"],
                    entry_fee=tr["efee_1"],
                    funding_pnl=tr["fund_1"],
                    half_fee=half_fee,
                    impact_exit=self._impact(tr["notional_1"], ti, si, tr["atr_pct"]),
                )
                pnl2 = time_exit_pnl(
                    direction=tr["btc_dir"],
                    entry_px=tr["btc_entry_px"],
                    close_px=c2,
                    margin=tr["margin_2"],
                    notional=tr["notional_2"],
                    entry_fee=tr["efee_2"],
                    funding_pnl=tr["fund_2"],
                    half_fee=half_fee,
                    impact_exit=self._impact(tr["notional_2"], ti, self.btc_si, tr["btc_atr_pct"]),
                )
                closed_now = True
                exit_reason = "TIME" if tr["bars_held"] >= tr["max_bars"] else "EOD"
            if closed_now:
                net_pnl = pnl1 + pnl2
                self.free_cash += tr["margin"] + net_pnl
                self.closed_trades.append(
                    {
                        "engine": self.name,
                        "sym": tr["sym"],
                        "dir": tr["dir"],
                        "is_pair": True,
                        "lev": tr["lev"],
                        "bars_held": tr["bars_held"],
                        "ret_on_margin": net_pnl / tr["margin"],
                        "net_pnl": net_pnl,
                        "exit_reason": exit_reason,
                        "t_ms": t_ms,
                    }
                )
            else:
                if self.be_mode:
                    fav1 = tr["dir"] * (c1 / tr["entry_px"] - 1.0)
                    tr["best_fav"] = max(float(tr.get("best_fav") or 0.0), fav1)
                    if tr["best_fav"] >= 2.0 * tr["atr_pct"]:
                        tr["stop_px1"] = min(tr["stop_px1"], tr["entry_px"] * 1.004)
                still_open.append(tr)
        self.open_trades = still_open
        if (is_day_close or is_last_bar) and self.pa_map is not None and self.free_cash > 0.0:
            self.free_cash += self.free_cash * self._aw(day_str)
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def to_state(self) -> dict[str, Any]:
        return {
            "free_cash": self.free_cash,
            "open_trades": self.open_trades,
            "n_adv_capped": self.n_adv_capped,
            "total_impact_cost": self.total_impact_cost,
            "seen_scores": self.seen_scores[-500:],
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_trades = list(state.get("open_trades", []))
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))
        self.seen_scores = list(state.get("seen_scores") or [])
