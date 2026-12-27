"""4H synchronized paper sleeves matching the verified Super-Fusion engines."""

from __future__ import annotations

from typing import Any

import numpy as np

from superfusion.constants import (
    BASIS_REBAL_DAYS,
    BASIS_TOP_K,
    CASCADE_DROP,
    CASCADE_HOLD_BARS,
    CASCADE_MAX_SLOTS,
    CASCADE_SLOT_ALLOC,
    LIQ_EQUITY_FRAC,
    MIN_ADV_USD,
    V4_MAX_BARS,
    V4_MAX_SLOTS,
    V4_SLOT_ALLOC,
)
from superfusion.data.market import MarketData
from superfusion.engines.basis_carry import basis_target_weights, dvol_gate_ok
from superfusion.engines.cascade import cascade_candidates
from superfusion.paper.impact import calc_impact_leg, capacity_cap_eur
from superfusion.paper.leakfree import causal_conv_mult, qvol_lag1
from superfusion.paper.risk import (
    check_stop_and_liq,
    resolve_basis_sl_lev,
    resolve_btc_hedge_sl_lev,
    resolve_cascade_sl_lev,
    resolve_v4_sl_lev_scaled,
    time_exit_pnl,
)
from superfusion.safety import assert_paper_only


def _finite_or(value: float, fallback: float) -> float:
    return float(value) if np.isfinite(value) else float(fallback)


class V4Sleeve:
    def __init__(
        self,
        name: str,
        mkt: MarketData,
        sig_by_ms: dict,
        pa_map: dict[str, float] | None,
        initial_capital: float,
        l_cap: float,
        hedge_ratio: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        min_adv_usd: float = MIN_ADV_USD,
        aw_default: float = 0.0,
        sl_scale: float = 1.0,
        conv_mode: bool = False,
        be_mode: bool = False,
        use_qvol_lag1: bool = False,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.sig_by_ms = sig_by_ms
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.l_cap = float(l_cap)
        self.hedge_ratio = float(hedge_ratio)
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.min_adv_usd = float(min_adv_usd)
        self.btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
        self.max_slots = V4_MAX_SLOTS
        self.max_bars = V4_MAX_BARS
        self.slot_alloc = V4_SLOT_ALLOC
        self.sl_scale = float(sl_scale)
        self.conv_mode = bool(conv_mode)
        self.be_mode = bool(be_mode)
        self.seen_scores: list[float] = []
        self.qvol = qvol_lag1(mkt) if use_qvol_lag1 else mkt.qvol
        self.free_cash = float(initial_capital)
        self.open_trades: list[dict[str, Any]] = []
        self.closed_trades: list[dict[str, Any]] = []
        self.n_adv_capped = 0
        self.n_low_adv_skipped = 0
        self.total_impact_cost = 0.0

    def _aw(self, day_str: str) -> float:
        if self.pa_map is None:
            return 0.0
        return float(self.pa_map.get(day_str, self.aw_default))

    def _open_mtm(self, ti: int, use_open: bool) -> float:
        P = self.mkt.open if use_open else self.mkt.close
        mtm = 0.0
        for tr in self.open_trades:
            if not tr["is_pair"]:
                px = _finite_or(P[ti, tr["si"]], tr["last_px"])
                u = tr["notional"] * tr["dir"] * (px / tr["entry_px"] - 1.0)
                mtm += max(0.0, tr["margin"] - tr["entry_fee"] + tr["funding_pnl"] + u)
            else:
                px1 = _finite_or(P[ti, tr["si"]], tr["last_px"])
                px2 = _finite_or(P[ti, self.btc_si], tr["btc_last_px"])
                u1 = tr["notional_1"] * tr["dir"] * (px1 / tr["entry_px"] - 1.0)
                u2 = tr["notional_2"] * tr["btc_dir"] * (px2 / tr["btc_entry_px"] - 1.0)
                mtm += max(0.0, tr["margin_1"] - tr["efee_1"] + tr["fund_1"] + u1)
                mtm += max(0.0, tr["margin_2"] - tr["efee_2"] + tr["fund_2"] + u2)
        return mtm

    def equity(self, ti: int) -> float:
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def _impact(self, notional: float, ti: int, si: int, atr: float) -> float:
        if not self.use_real_liq:
            return 0.0
        return calc_impact_leg(notional, self.qvol[ti, si], self.mkt.sigma4h[ti, si], atr)

    def _scale_sl_lev(self, sl_pct: float, lev: float) -> tuple[float, float]:
        if self.sl_scale == 1.0:
            return sl_pct, lev
        sl_pct = float(sl_pct) * self.sl_scale
        lev = min(float(self.l_cap), 0.80 / max(sl_pct, 1e-9))
        return sl_pct, lev

    def _slot_margin(self, score: float, active_mtm_open: float) -> float:
        conv_m = causal_conv_mult(self.seen_scores, float(score)) if self.conv_mode else 1.0
        alloc = min(0.65, self.slot_alloc * conv_m)
        return min(alloc * active_mtm_open, self.free_cash)

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = self.mkt.open, self.mkt.high, self.mkt.low, self.mkt.close, self.mkt.fund
        ADV, QV = self.mkt.adv30, self.qvol
        btc_si = self.btc_si
        half_fee = self.half_fee
        active_mtm_open = self.free_cash + self._open_mtm(ti, use_open=True)
        open_syms = {tr["si"] for tr in self.open_trades}

        if t_ms in self.sig_by_ms and len(self.open_trades) < self.max_slots and active_mtm_open > 0.01:
            bar_scores: list[float] = []
            for si, sym, direction, score, atr_pct, btc_atr_pct, is_pair, _adv, _sig1d in self.sig_by_ms[t_ms]:
                if len(self.open_trades) >= self.max_slots:
                    break
                if si in open_syms:
                    continue
                entry_px = opens[ti, si]
                if not np.isfinite(entry_px) or entry_px <= 0.0:
                    continue
                if self.use_real_liq:
                    adv_s = ADV[ti, si]
                    qv_s = QV[ti, si]
                    if not np.isfinite(adv_s) or adv_s < self.min_adv_usd or not np.isfinite(qv_s) or qv_s <= 0.0:
                        self.n_low_adv_skipped += 1
                        continue
                bar_scores.append(float(score))
                target_margin = self._slot_margin(float(score), active_mtm_open)
                if target_margin < 0.01:
                    break
                is_pure_alt_short = (not is_pair) and (direction == -1) and (si != btc_si)
                apply_asym_hedge = is_pure_alt_short and (self.hedge_ratio > 0.0)

                if (not is_pair) and (not apply_asym_hedge):
                    sl_pct, lev = self._scale_sl_lev(*resolve_v4_sl_lev_scaled(self.l_cap, atr_pct))
                    target_notional = target_margin * lev
                    imp_rate = 0.0
                    if self.use_real_liq:
                        cap_eur = capacity_cap_eur(ADV[ti, si], QV[ti, si], self.adv_cap_frac, self.bar_cap_frac)
                        if target_notional > cap_eur:
                            notional = max(0.0, cap_eur)
                            margin = notional / lev
                            self.n_adv_capped += 1
                        else:
                            notional = target_notional
                            margin = target_margin
                        if margin < 0.01:
                            continue
                        imp_rate = self._impact(notional, ti, si, atr_pct)
                    else:
                        notional = target_notional
                        margin = target_margin
                    entry_fee = notional * (half_fee + imp_rate)
                    self.total_impact_cost += notional * imp_rate
                    stop_px = entry_px * (1.0 - sl_pct) if direction == 1 else entry_px * (1.0 + sl_pct)
                    self.free_cash -= margin
                    open_syms.add(si)
                    self.open_trades.append(
                        {
                            "is_pair": False,
                            "si": si,
                            "sym": sym,
                            "dir": direction,
                            "entry_px": entry_px,
                            "last_px": entry_px,
                            "atr_pct": atr_pct,
                            "btc_atr_pct": btc_atr_pct,
                            "sl_pct": sl_pct,
                            "lev": lev,
                            "margin": margin,
                            "notional": notional,
                            "entry_fee": entry_fee,
                            "funding_pnl": 0.0,
                            "stop_px": stop_px,
                            "bars_held": 0,
                            "max_bars": self.max_bars,
                            "engine": self.name,
                        }
                    )
                elif apply_asym_hedge:
                    btc_entry_px = opens[ti, btc_si]
                    if not np.isfinite(btc_entry_px) or btc_entry_px <= 0.0:
                        continue
                    sl1, lev1 = self._scale_sl_lev(*resolve_v4_sl_lev_scaled(self.l_cap, atr_pct))
                    sl2, lev2 = self._scale_sl_lev(*resolve_btc_hedge_sl_lev(self.l_cap, btc_atr_pct))
                    m1_t = target_margin / (1.0 + self.hedge_ratio * (lev1 / lev2))
                    m2_t = target_margin - m1_t
                    n1_t = m1_t * lev1
                    n2_t = m2_t * lev2
                    if self.use_real_liq:
                        cap1 = capacity_cap_eur(ADV[ti, si], QV[ti, si], self.adv_cap_frac, self.bar_cap_frac)
                        cap2 = capacity_cap_eur(ADV[ti, btc_si], QV[ti, btc_si], self.adv_cap_frac, self.bar_cap_frac)
                        max_n1 = min(cap1, cap2 / self.hedge_ratio)
                        if n1_t > max_n1:
                            n1 = max(0.0, max_n1)
                            n2 = self.hedge_ratio * n1
                            m1 = n1 / lev1
                            m2 = n2 / lev2
                            margin = m1 + m2
                            self.n_adv_capped += 1
                        else:
                            n1, n2, m1, m2 = n1_t, n2_t, m1_t, m2_t
                            margin = target_margin
                        if margin < 0.01:
                            continue
                        imp1 = self._impact(n1, ti, si, atr_pct)
                        imp2 = self._impact(n2, ti, btc_si, btc_atr_pct)
                    else:
                        n1, n2, m1, m2 = n1_t, n2_t, m1_t, m2_t
                        margin = target_margin
                        imp1 = imp2 = 0.0
                    efee1 = n1 * (half_fee + imp1)
                    efee2 = n2 * (half_fee + imp2)
                    self.total_impact_cost += n1 * imp1 + n2 * imp2
                    self.free_cash -= margin
                    open_syms.add(si)
                    self.open_trades.append(
                        {
                            "is_pair": True,
                            "si": si,
                            "sym": sym,
                            "dir": direction,
                            "btc_dir": 1,
                            "entry_px": entry_px,
                            "last_px": entry_px,
                            "btc_entry_px": btc_entry_px,
                            "btc_last_px": btc_entry_px,
                            "atr_pct": atr_pct,
                            "btc_atr_pct": btc_atr_pct,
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
                            "stop_px1": entry_px * (1.0 + sl1),
                            "stop_px2": btc_entry_px * (1.0 - sl2),
                            "bars_held": 0,
                            "max_bars": self.max_bars,
                            "engine": self.name,
                        }
                    )
                else:
                    btc_entry_px = opens[ti, btc_si]
                    if not np.isfinite(btc_entry_px) or btc_entry_px <= 0.0:
                        continue
                    sl1, lev1 = self._scale_sl_lev(*resolve_v4_sl_lev_scaled(self.l_cap, atr_pct))
                    sl2, lev2 = self._scale_sl_lev(*resolve_v4_sl_lev_scaled(self.l_cap, btc_atr_pct))
                    lev_pair = min(lev1, lev2)
                    m_half = 0.5 * target_margin
                    n_leg = m_half * lev_pair
                    if self.use_real_liq:
                        cap1 = capacity_cap_eur(ADV[ti, si], QV[ti, si], self.adv_cap_frac, self.bar_cap_frac)
                        cap2 = capacity_cap_eur(ADV[ti, btc_si], QV[ti, btc_si], self.adv_cap_frac, self.bar_cap_frac)
                        cap_leg = min(cap1, cap2)
                        if n_leg > cap_leg:
                            n_leg = max(0.0, cap_leg)
                            m_half = n_leg / lev_pair
                            margin = 2.0 * m_half
                            self.n_adv_capped += 1
                        else:
                            margin = target_margin
                        if margin < 0.01:
                            continue
                        imp1 = self._impact(n_leg, ti, si, atr_pct)
                        imp2 = self._impact(n_leg, ti, btc_si, btc_atr_pct)
                    else:
                        margin = target_margin
                        imp1 = imp2 = 0.0
                    efee1 = n_leg * (half_fee + imp1)
                    efee2 = n_leg * (half_fee + imp2)
                    self.total_impact_cost += n_leg * (imp1 + imp2)
                    btc_dir = -direction
                    self.free_cash -= margin
                    open_syms.add(si)
                    self.open_trades.append(
                        {
                            "is_pair": True,
                            "si": si,
                            "sym": sym,
                            "dir": direction,
                            "btc_dir": btc_dir,
                            "entry_px": entry_px,
                            "last_px": entry_px,
                            "btc_entry_px": btc_entry_px,
                            "btc_last_px": btc_entry_px,
                            "atr_pct": atr_pct,
                            "btc_atr_pct": btc_atr_pct,
                            "lev": lev_pair,
                            "margin": margin,
                            "margin_1": m_half,
                            "margin_2": m_half,
                            "notional_1": n_leg,
                            "notional_2": n_leg,
                            "efee_1": efee1,
                            "efee_2": efee2,
                            "fund_1": 0.0,
                            "fund_2": 0.0,
                            "stop_px1": entry_px * (1.0 - sl1) if direction == 1 else entry_px * (1.0 + sl1),
                            "stop_px2": btc_entry_px * (1.0 - sl2) if btc_dir == 1 else btc_entry_px * (1.0 + sl2),
                            "bars_held": 0,
                            "max_bars": self.max_bars,
                            "engine": self.name,
                        }
                    )
            self.seen_scores.extend(bar_scores)

        still_open = []
        for tr in self.open_trades:
            tr["bars_held"] += 1
            if not tr["is_pair"]:
                si = tr["si"]
                px_o, px_h, px_l, px_c = opens[ti, si], highs[ti, si], lows[ti, si], closes[ti, si]
                if not np.isfinite(px_c):
                    px_o = px_h = px_l = px_c = tr["last_px"]
                else:
                    tr["last_px"] = px_c
                    px_o = _finite_or(px_o, px_c)
                    px_h = _finite_or(px_h, px_c)
                    px_l = _finite_or(px_l, px_c)
                fr = funds[ti, si]
                if fr != 0.0 and np.isfinite(fr):
                    tr["funding_pnl"] += -tr["dir"] * tr["notional"] * fr
                closed, reason, net_pnl = check_stop_and_liq(
                    direction=tr["dir"],
                    entry_px=tr["entry_px"],
                    stop_px=tr["stop_px"],
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["entry_fee"],
                    funding_pnl=tr["funding_pnl"],
                    open_px=px_o,
                    high_px=px_h,
                    low_px=px_l,
                    half_fee=half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
                )
                if not closed and (tr["bars_held"] >= tr["max_bars"] or is_last_bar):
                    x_imp = self._impact(tr["notional"], ti, si, tr["atr_pct"])
                    net_pnl = time_exit_pnl(
                        direction=tr["dir"],
                        entry_px=tr["entry_px"],
                        close_px=px_c,
                        margin=tr["margin"],
                        notional=tr["notional"],
                        entry_fee=tr["entry_fee"],
                        funding_pnl=tr["funding_pnl"],
                        half_fee=half_fee,
                        impact_exit=x_imp,
                    )
                    closed = True
                    reason = "TIME" if tr["bars_held"] >= tr["max_bars"] else "EOD"
                if closed:
                    self.free_cash += tr["margin"] + net_pnl
                    self.closed_trades.append(
                        {
                            "engine": self.name,
                            "sym": tr["sym"],
                            "dir": tr["dir"],
                            "is_pair": False,
                            "lev": tr["lev"],
                            "bars_held": tr["bars_held"],
                            "ret_on_margin": net_pnl / tr["margin"],
                            "net_pnl": net_pnl,
                            "exit_reason": reason,
                            "t_ms": t_ms,
                        }
                    )
                else:
                    if self.be_mode:
                        fav = tr["dir"] * (px_c / tr["entry_px"] - 1.0)
                        tr["best_fav"] = max(float(tr.get("best_fav") or 0.0), fav)
                        if tr["best_fav"] >= 2.0 * tr["atr_pct"]:
                            new_stop = tr["entry_px"] * (1.0 - 0.004 * tr["dir"])
                            if tr["dir"] == 1:
                                tr["stop_px"] = max(tr["stop_px"], new_stop)
                            else:
                                tr["stop_px"] = min(tr["stop_px"], new_stop)
                    still_open.append(tr)
            else:
                si = tr["si"]
                o1 = _finite_or(opens[ti, si], tr["last_px"])
                h1 = _finite_or(highs[ti, si], tr["last_px"])
                l1 = _finite_or(lows[ti, si], tr["last_px"])
                c1 = closes[ti, si]
                if not np.isfinite(c1):
                    o1 = h1 = l1 = c1 = tr["last_px"]
                else:
                    tr["last_px"] = c1
                o2 = _finite_or(opens[ti, btc_si], tr["btc_last_px"])
                h2 = _finite_or(highs[ti, btc_si], tr["btc_last_px"])
                l2 = _finite_or(lows[ti, btc_si], tr["btc_last_px"])
                c2 = closes[ti, btc_si]
                if not np.isfinite(c2):
                    o2 = h2 = l2 = c2 = tr["btc_last_px"]
                else:
                    tr["btc_last_px"] = c2
                fr1, fr2 = funds[ti, si], funds[ti, btc_si]
                if fr1 != 0.0 and np.isfinite(fr1):
                    tr["fund_1"] += -tr["dir"] * tr["notional_1"] * fr1
                if fr2 != 0.0 and np.isfinite(fr2):
                    tr["fund_2"] += -tr["btc_dir"] * tr["notional_2"] * fr2
                d1, d2 = tr["dir"], tr["btc_dir"]
                closed1, reason1, pnl1 = check_stop_and_liq(
                    direction=d1,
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
                    direction=d2,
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
                    impact_exit=self._impact(tr["notional_2"], ti, btc_si, tr["btc_atr_pct"]),
                )
                closed_now = closed1 or closed2
                exit_reason = ""
                if closed_now:
                    if not closed1:
                        pnl1 = time_exit_pnl(
                            direction=d1,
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
                            direction=d2,
                            entry_px=tr["btc_entry_px"],
                            close_px=c2,
                            margin=tr["margin_2"],
                            notional=tr["notional_2"],
                            entry_fee=tr["efee_2"],
                            funding_pnl=tr["fund_2"],
                            half_fee=half_fee,
                            impact_exit=self._impact(tr["notional_2"], ti, btc_si, tr["btc_atr_pct"]),
                        )
                    exit_reason = "LIQ" if (reason1 == "LIQ" or reason2 == "LIQ") else "SL"
                elif tr["bars_held"] >= tr["max_bars"] or is_last_bar:
                    pnl1 = time_exit_pnl(
                        direction=d1,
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
                        direction=d2,
                        entry_px=tr["btc_entry_px"],
                        close_px=c2,
                        margin=tr["margin_2"],
                        notional=tr["notional_2"],
                        entry_fee=tr["efee_2"],
                        funding_pnl=tr["fund_2"],
                        half_fee=half_fee,
                        impact_exit=self._impact(tr["notional_2"], ti, btc_si, tr["btc_atr_pct"]),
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
                            "dir": d1,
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
                            new_stop1 = tr["entry_px"] * (1.0 - 0.004 * tr["dir"])
                            if tr["dir"] == -1:
                                tr["stop_px1"] = min(tr["stop_px1"], new_stop1)
                            else:
                                tr["stop_px1"] = max(tr["stop_px1"], new_stop1)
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
            "n_low_adv_skipped": self.n_low_adv_skipped,
            "total_impact_cost": self.total_impact_cost,
            "seen_scores": self.seen_scores[-500:],
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_trades = list(state.get("open_trades", []))
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.n_low_adv_skipped = int(state.get("n_low_adv_skipped", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))
        self.seen_scores = list(state.get("seen_scores") or [])


class CascadeSleeve:
    def __init__(
        self,
        name: str,
        mkt: MarketData,
        casc: dict,
        pa_map: dict[str, float] | None,
        initial_capital: float,
        drop_thresh: float,
        oi_strict: bool,
        hold_bars: int,
        l_cap: float,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        min_adv_usd: float = MIN_ADV_USD,
        aw_default: float = 0.0,
        use_qvol_lag1: bool = False,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.casc = casc
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.drop_thresh = float(drop_thresh)
        self.oi_strict = bool(oi_strict)
        self.hold_bars = int(hold_bars)
        self.l_cap = float(l_cap)
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.min_adv_usd = float(min_adv_usd)
        self.max_slots = CASCADE_MAX_SLOTS
        self.slot_alloc = CASCADE_SLOT_ALLOC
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

    def _open_mtm(self, ti: int, use_open: bool) -> float:
        P = self.mkt.open if use_open else self.mkt.close
        mtm = 0.0
        for tr in self.open_trades:
            px = _finite_or(P[ti, tr["si"]], tr["last_px"])
            u = tr["notional"] * (px / tr["entry_px"] - 1.0)
            mtm += max(0.0, tr["margin"] - tr["entry_fee"] + tr["funding_pnl"] + u)
        return mtm

    def equity(self, ti: int) -> float:
        return self.free_cash + self._open_mtm(ti, use_open=False)

    def _impact(self, notional: float, ti: int, si: int, atr: float) -> float:
        if not self.use_real_liq:
            return 0.0
        return calc_impact_leg(notional, self.qvol[ti, si], self.mkt.sigma4h[ti, si], atr)

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = self.mkt.open, self.mkt.high, self.mkt.low, self.mkt.close, self.mkt.fund
        QV, ADV = self.qvol, self.mkt.adv30
        half_fee = self.half_fee
        active_mtm_open = self.free_cash + self._open_mtm(ti, use_open=True)
        open_syms = {tr["si"] for tr in self.open_trades}

        if ti > 0 and len(self.open_trades) < self.max_slots and active_mtm_open > 0.01 and self.free_cash > 0.01:
            sig_ti = ti - 1
            atr_row = self.casc["atr14_pct"][sig_ti, :]
            for si in cascade_candidates(
                self.casc, sig_ti, self.drop_thresh, self.oi_strict, self.min_adv_usd
            ):
                if len(self.open_trades) >= self.max_slots:
                    break
                if si in open_syms:
                    continue
                entry_px = opens[ti, si]
                if not np.isfinite(entry_px) or entry_px <= 0.0:
                    continue
                atr_p = float(atr_row[si]) if np.isfinite(atr_row[si]) else 0.04
                sl_pct, lev = resolve_cascade_sl_lev(self.l_cap, atr_p)
                target_margin = min(self.slot_alloc * active_mtm_open, self.free_cash)
                if target_margin < 0.01:
                    break
                target_notional = target_margin * lev
                if self.use_real_liq:
                    qv_s = QV[ti, si]
                    if not np.isfinite(qv_s) or qv_s <= 0.0:
                        continue
                    cap_eur = capacity_cap_eur(ADV[sig_ti, si], qv_s, self.adv_cap_frac, self.bar_cap_frac)
                    if target_notional > cap_eur:
                        notional = max(0.0, cap_eur)
                        margin = notional / lev
                        self.n_adv_capped += 1
                    else:
                        notional = target_notional
                        margin = target_margin
                    if margin < 0.01:
                        continue
                    imp_rate = self._impact(notional, ti, si, atr_p)
                else:
                    notional = target_notional
                    margin = target_margin
                    imp_rate = 0.0
                entry_fee = notional * (half_fee + imp_rate)
                self.total_impact_cost += notional * imp_rate
                self.free_cash -= margin
                open_syms.add(si)
                self.open_trades.append(
                    {
                        "si": si,
                        "sym": self.mkt.symbols[si],
                        "dir": 1,
                        "entry_px": entry_px,
                        "last_px": entry_px,
                        "atr_pct": atr_p,
                        "lev": lev,
                        "margin": margin,
                        "notional": notional,
                        "entry_fee": entry_fee,
                        "funding_pnl": 0.0,
                        "stop_px": entry_px * (1.0 - sl_pct),
                        "bars_held": 0,
                        "max_bars": self.hold_bars,
                        "engine": self.name,
                    }
                )

        still_open = []
        for tr in self.open_trades:
            tr["bars_held"] += 1
            si = tr["si"]
            px_o, px_h, px_l, px_c = opens[ti, si], highs[ti, si], lows[ti, si], closes[ti, si]
            if not np.isfinite(px_c):
                px_o = px_h = px_l = px_c = tr["last_px"]
            else:
                tr["last_px"] = px_c
                px_o = _finite_or(px_o, px_c)
                px_h = _finite_or(px_h, px_c)
                px_l = _finite_or(px_l, px_c)
            fr = funds[ti, si]
            if fr != 0.0 and np.isfinite(fr):
                tr["funding_pnl"] += -tr["notional"] * fr
            closed, reason, net_pnl = check_stop_and_liq(
                direction=1,
                entry_px=tr["entry_px"],
                stop_px=tr["stop_px"],
                margin=tr["margin"],
                notional=tr["notional"],
                entry_fee=tr["entry_fee"],
                funding_pnl=tr["funding_pnl"],
                open_px=px_o,
                high_px=px_h,
                low_px=px_l,
                half_fee=half_fee,
                impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
            )
            if not closed and (tr["bars_held"] >= tr["max_bars"] or is_last_bar):
                net_pnl = time_exit_pnl(
                    direction=1,
                    entry_px=tr["entry_px"],
                    close_px=px_c,
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["entry_fee"],
                    funding_pnl=tr["funding_pnl"],
                    half_fee=half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
                )
                closed = True
                reason = "TIME" if tr["bars_held"] >= tr["max_bars"] else "EOD"
            if closed:
                self.free_cash += tr["margin"] + net_pnl
                self.closed_trades.append(
                    {
                        "engine": self.name,
                        "sym": tr["sym"],
                        "dir": 1,
                        "is_pair": False,
                        "lev": tr["lev"],
                        "bars_held": tr["bars_held"],
                        "ret_on_margin": net_pnl / tr["margin"],
                        "net_pnl": net_pnl,
                        "exit_reason": reason,
                        "t_ms": t_ms,
                    }
                )
            else:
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
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_trades = list(state.get("open_trades", []))
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))


class BasisCarrySleeve:
    def __init__(
        self,
        name: str,
        mkt: MarketData,
        ind: dict,
        pa_map: dict[str, float] | None,
        initial_capital: float,
        target_lev: float,
        rebal_days: int,
        top_k: int,
        gate_mode: str,
        fee_rt: float,
        use_real_liq: bool,
        adv_cap_frac: float,
        bar_cap_frac: float,
        min_adv_usd: float = MIN_ADV_USD,
        aw_default: float = 0.0,
        use_qvol_lag1: bool = False,
    ) -> None:
        assert_paper_only()
        self.name = name
        self.mkt = mkt
        self.ind = ind
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.target_lev = float(target_lev)
        self.rebal_days = int(rebal_days)
        self.top_k = int(top_k)
        self.gate_mode = gate_mode
        self.half_fee = float(fee_rt) / 2.0
        self.use_real_liq = bool(use_real_liq)
        self.adv_cap_frac = float(adv_cap_frac)
        self.bar_cap_frac = float(bar_cap_frac)
        self.min_adv_usd = float(min_adv_usd)
        self.free_cash = float(initial_capital)
        self.open_legs: dict[int, dict[str, Any]] = {}
        self.closed_trades: list[dict[str, Any]] = []
        self.day_counter = 0
        self.n_adv_capped = 0
        self.total_impact_cost = 0.0
        self.qvol = qvol_lag1(mkt) if use_qvol_lag1 else mkt.qvol

    def _aw(self, day_str: str) -> float:
        if self.pa_map is None:
            return 0.0
        return float(self.pa_map.get(day_str, self.aw_default))

    def _open_mtm(self, ti: int) -> float:
        mtm = 0.0
        for si, tr in self.open_legs.items():
            px_c = _finite_or(self.mkt.close[ti, si], tr["last_px"])
            u = tr["notional"] * tr["dir"] * (px_c / tr["entry_px"] - 1.0)
            mtm += max(0.0, tr["margin"] - tr["entry_fee"] + tr["funding_pnl"] + u)
        return mtm

    def equity(self, ti: int) -> float:
        return self.free_cash + self._open_mtm(ti)

    def _impact(self, notional: float, ti: int, si: int, atr: float) -> float:
        if not self.use_real_liq:
            return 0.0
        return calc_impact_leg(notional, self.qvol[ti, si], self.mkt.sigma4h[ti, si], atr)

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        opens, highs, lows, closes, funds = self.mkt.open, self.mkt.high, self.mkt.low, self.mkt.close, self.mkt.fund
        QV, ADV = self.qvol, self.mkt.adv30
        di = int(self.ind["bar_di"][ti])
        day_close = bool(self.ind["is_day_close"][ti])
        half_fee = self.half_fee
        to_remove = []
        for si, tr in self.open_legs.items():
            h_px, l_px, c_px = highs[ti, si], lows[ti, si], closes[ti, si]
            o_px = opens[ti, si] if np.isfinite(opens[ti, si]) else c_px
            if not (np.isfinite(h_px) and np.isfinite(l_px) and np.isfinite(c_px)):
                continue
            tr["last_px"] = c_px
            tr["bars_held"] += 1
            fr = funds[ti, si]
            if fr != 0.0 and np.isfinite(fr):
                tr["funding_pnl"] += -tr["dir"] * tr["notional"] * fr
            closed, reason, net_pnl = check_stop_and_liq(
                direction=tr["dir"],
                entry_px=tr["entry_px"],
                stop_px=tr["stop_px"],
                margin=tr["margin"],
                notional=tr["notional"],
                entry_fee=tr["entry_fee"],
                funding_pnl=tr["funding_pnl"],
                open_px=o_px,
                high_px=h_px,
                low_px=l_px,
                half_fee=half_fee,
                impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
            )
            if not closed and is_last_bar:
                net_pnl = time_exit_pnl(
                    direction=tr["dir"],
                    entry_px=tr["entry_px"],
                    close_px=c_px,
                    margin=tr["margin"],
                    notional=tr["notional"],
                    entry_fee=tr["entry_fee"],
                    funding_pnl=tr["funding_pnl"],
                    half_fee=half_fee,
                    impact_exit=self._impact(tr["notional"], ti, si, tr["atr_pct"]),
                )
                closed = True
                reason = "EOD"
            if closed:
                self.free_cash += tr["margin"] + net_pnl
                self.closed_trades.append(
                    {
                        "engine": self.name,
                        "sym": tr["sym"],
                        "dir": tr["dir"],
                        "lev": tr["lev"],
                        "bars_held": tr["bars_held"],
                        "ret_on_margin": net_pnl / max(tr["margin"], 1e-9),
                        "net_pnl": net_pnl,
                        "exit_reason": reason,
                        "t_ms": t_ms,
                    }
                )
                to_remove.append(si)
        for si in to_remove:
            del self.open_legs[si]

        if day_close or is_last_bar:
            if self.pa_map is not None and self.gate_mode != "none" and self.free_cash > 1e-6:
                self.free_cash *= 1.0 + self._aw(day_str)
            if day_close and (not is_last_bar):
                do_rebal = self.day_counter % self.rebal_days == 0
                self.day_counter += 1
            else:
                do_rebal = False
            if do_rebal:
                gate_ok = True
                if self.gate_mode == "dvol":
                    gate_ok = dvol_gate_ok(float(self.ind["dvol_4h"][ti]), float(self.ind["btc_rv_7d_ann"][ti]))
                eq_now = self.free_cash + self._open_mtm(ti)
                target_weights = {}
                if gate_ok and eq_now > 1e-6:
                    target_weights = basis_target_weights(self.mkt, self.ind, ti, self.top_k, self.min_adv_usd)
                retained_old_notional = {}
                for si, tr in list(self.open_legs.items()):
                    px_c = _finite_or(closes[ti, si], tr["last_px"])
                    new_w = target_weights.get(si, 0.0)
                    same_dir = (new_w > 0 and tr["dir"] == 1) or (new_w < 0 and tr["dir"] == -1)
                    if same_dir:
                        net_pnl = time_exit_pnl(
                            direction=tr["dir"],
                            entry_px=tr["entry_px"],
                            close_px=px_c,
                            margin=tr["margin"],
                            notional=tr["notional"],
                            entry_fee=tr["entry_fee"],
                            funding_pnl=tr["funding_pnl"],
                            half_fee=0.0,
                            impact_exit=0.0,
                        )
                        # Research roll keeps mark-to-market without charging a full exit fee.
                        eff_m = tr["margin"] - tr["entry_fee"] + tr["funding_pnl"]
                        unreal = tr["notional"] * tr["dir"] * (px_c / tr["entry_px"] - 1.0)
                        net_pnl = max(-tr["margin"], eff_m + unreal - tr["margin"])
                        self.free_cash += tr["margin"] + net_pnl
                        retained_old_notional[si] = tr["notional"]
                        reason = "ROLL"
                    else:
                        x_imp = self._impact(tr["notional"], ti, si, tr["atr_pct"])
                        net_pnl = time_exit_pnl(
                            direction=tr["dir"],
                            entry_px=tr["entry_px"],
                            close_px=px_c,
                            margin=tr["margin"],
                            notional=tr["notional"],
                            entry_fee=tr["entry_fee"],
                            funding_pnl=tr["funding_pnl"],
                            half_fee=half_fee,
                            impact_exit=x_imp,
                        )
                        self.free_cash += tr["margin"] + net_pnl
                        reason = "REBAL"
                    self.closed_trades.append(
                        {
                            "engine": self.name,
                            "sym": tr["sym"],
                            "dir": tr["dir"],
                            "lev": tr["lev"],
                            "bars_held": tr["bars_held"],
                            "ret_on_margin": net_pnl / max(tr["margin"], 1e-9),
                            "net_pnl": net_pnl,
                            "exit_reason": reason,
                            "t_ms": t_ms,
                        }
                    )
                self.open_legs = {}
                if target_weights and self.free_cash > 1e-6:
                    eq_rebal = self.free_cash
                    for si, w in target_weights.items():
                        px = closes[ti, si]
                        ap = self.ind["atr14_pct"][di, si]
                        if not (np.isfinite(px) and np.isfinite(ap) and px > 0):
                            continue
                        direction = 1 if w > 0 else -1
                        margin = min(eq_rebal * abs(w), self.free_cash)
                        if margin <= 1e-6:
                            continue
                        cat_sl_pct, lev_eff = resolve_basis_sl_lev(self.target_lev, float(ap))
                        notional = margin * lev_eff
                        if self.use_real_liq:
                            cap_adv = self.adv_cap_frac * ADV[ti, si]
                            cap_bar = self.bar_cap_frac * QV[ti, si] if np.isfinite(QV[ti, si]) and QV[ti, si] > 0 else cap_adv
                            max_not = min(cap_adv, cap_bar) / 1.08
                            # Research caps BasisCarry notional in USD without EUR conversion.
                            max_not = min(cap_adv, cap_bar)
                            if notional > max_not:
                                notional = max(0.0, max_not)
                                margin = notional / lev_eff
                                self.n_adv_capped += 1
                            if margin <= 1e-6:
                                continue
                        if si in retained_old_notional:
                            delta_not = abs(notional - retained_old_notional[si])
                            e_imp = self._impact(delta_not, ti, si, float(ap)) if delta_not > 1e-6 else 0.0
                            entry_fee = delta_not * (half_fee + e_imp)
                        else:
                            e_imp = self._impact(notional, ti, si, float(ap))
                            entry_fee = notional * (half_fee + e_imp)
                        self.total_impact_cost += (delta_not if si in retained_old_notional else notional) * e_imp
                        self.free_cash -= margin
                        stop_px = px * (1.0 - cat_sl_pct) if direction == 1 else px * (1.0 + cat_sl_pct)
                        self.open_legs[si] = {
                            "si": si,
                            "sym": self.mkt.symbols[si],
                            "dir": direction,
                            "entry_px": px,
                            "last_px": px,
                            "atr_pct": float(ap),
                            "lev": lev_eff,
                            "margin": margin,
                            "notional": notional,
                            "entry_fee": entry_fee,
                            "funding_pnl": 0.0,
                            "stop_px": stop_px,
                            "bars_held": 0,
                            "engine": self.name,
                        }
        return self.free_cash + self._open_mtm(ti)

    def to_state(self) -> dict[str, Any]:
        return {
            "free_cash": self.free_cash,
            "open_legs": {str(k): v for k, v in self.open_legs.items()},
            "day_counter": self.day_counter,
            "n_adv_capped": self.n_adv_capped,
            "total_impact_cost": self.total_impact_cost,
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))
        self.open_legs = {int(k): v for k, v in (state.get("open_legs") or {}).items()}
        self.day_counter = int(state.get("day_counter", 0))
        self.n_adv_capped = int(state.get("n_adv_capped", 0))
        self.total_impact_cost = float(state.get("total_impact_cost", 0.0))


class AllWeatherSleeve:
    def __init__(self, name: str, pa_map: dict[str, float] | None, initial_capital: float, aw_default: float = 0.0) -> None:
        self.name = name
        self.pa_map = pa_map
        self.aw_default = aw_default
        self.free_cash = float(initial_capital)
        self.closed_trades: list[dict[str, Any]] = []
        self.open_trades: list[dict[str, Any]] = []
        self.n_adv_capped = 0
        self.total_impact_cost = 0.0

    def equity(self, ti: int) -> float:
        return self.free_cash

    def step_bar(self, ti: int, t_ms: int, is_last_bar: bool, is_day_close: bool, day_str: str) -> float:
        if (is_day_close or is_last_bar) and self.free_cash > 0.0:
            r = self.aw_default if self.pa_map is None else float(self.pa_map.get(day_str, self.aw_default))
            self.free_cash *= 1.0 + r
        return self.free_cash

    def to_state(self) -> dict[str, Any]:
        return {"free_cash": self.free_cash}

    def load_state(self, state: dict[str, Any]) -> None:
        self.free_cash = float(state.get("free_cash", self.free_cash))


# Keep unused imports referenced for research-parity constants.
_ = (CASCADE_DROP, CASCADE_HOLD_BARS, BASIS_REBAL_DAYS, BASIS_TOP_K, LIQ_EQUITY_FRAC)
