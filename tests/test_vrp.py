import math

import numpy as np

from superfusion.engines.vrp_altbeta import build_vrp_arrays, vrp_entry_ok, vrp_short_candidates
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.paper.risk import resolve_vrp_sl_lev
from superfusion.profiles import get_profile


def test_vrp_formulas_and_entry_gate(market):
    arrays = build_vrp_arrays(market)
    i = market.n_t - 1
    btc_si = market.sym_to_idx["BTCUSDT"]
    r = math.log(market.close[i, btc_si] / market.close[i - 1, btc_si])
    assert abs(arrays["r_btc"][i] - r) < 1e-12
    window = arrays["r_btc"][i - 83 : i + 1]
    expected_rv = float(np.std(window, ddof=1) * math.sqrt(2190.0) * 100.0)
    assert abs(arrays["rv_14d_ann"][i] - expected_rv) < 1e-9
    assert abs(arrays["btc_ret_72h"][i] - (market.close[i, btc_si] / market.close[i - 18, btc_si] - 1.0)) < 1e-12

    arrays["vrp_14d"][i] = 4.0
    arrays["btc_ret_72h"][i] = -0.03
    assert vrp_entry_ok(arrays, i) is True
    arrays["vrp_14d"][i] = -1.0
    assert vrp_entry_ok(arrays, i) is False


def test_vrp_selects_highest_beta_eligible_alts(market):
    arrays = build_vrp_arrays(market)
    i = market.n_t - 2
    arrays["vrp_14d"][i] = 5.0
    arrays["btc_ret_72h"][i] = -0.02
    market.adv30[i, :] = 20_000_000.0
    arrays["beta_30d"][i, :] = 0.5
    arrays["beta_30d"][i, 1] = 1.8
    arrays["beta_30d"][i, 2] = 1.4
    arrays["beta_30d"][i, 3] = 0.9
    picks = vrp_short_candidates(market, arrays, i, top_k=2)
    assert picks == [1, 2]


def test_vrp_stop_leverage_scaling():
    sl, sl2, lev, lev2 = resolve_vrp_sl_lev(3.0, 0.04, 0.03)
    assert abs(sl - 0.18) < 1e-12
    assert abs(sl2 - 0.135) < 1e-12
    assert lev <= 3.0
    assert lev2 <= 3.0
    sl_hi, sl2_hi, lev_hi, lev2_hi = resolve_vrp_sl_lev(4.5, 0.04, 0.03)
    assert sl_hi <= min(0.25, 0.80 / 4.5) + 1e-12
    assert sl2_hi <= min(0.20, 0.80 / 4.5) + 1e-12
    assert lev_hi <= 4.5
    assert lev2_hi <= 4.5


def test_sf5_profile_builds_vrp_sleeve(market, tmp_cfg):
    tmp_cfg.profile = "SF5_45H75_25Casc_15BC_15VRP"
    tmp_cfg.train_if_missing = False
    port = build_portfolio_from_config(market, tmp_cfg, sig_by_ms={})
    assert "VRP" in port.sleeves
    assert port.sleeves["VRP"].l_cap == 3.0
    assert get_profile(tmp_cfg.profile).lev_mult == 1.0
