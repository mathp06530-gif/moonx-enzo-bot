from superfusion.engines.basis_carry import basis_target_weights, build_basis_indicators, dvol_gate_ok
from superfusion.engines.cascade import build_cascade_arrays, cascade_candidates
from superfusion.engines.features import build_feature_frame, build_regime_frame
from superfusion.engines.v4_sniper import V4Predictor, add_causal_top2_thresholds, build_v4_signals


def test_cascade_strict_flush_requires_oi_and_volume(market):
    casc = build_cascade_arrays(market)
    # Force a synthetic cascade on the last completed signal bar.
    ti = market.n_t - 2
    casc["ret_4h"][ti, 1] = -0.07
    casc["oi_chg_4h"][ti, 1] = -0.03
    casc["vol_ratio_7d"][ti, 1] = 2.4
    casc["adv30"][ti, 1] = 20_000_000.0
    hits = cascade_candidates(casc, ti, drop_thresh=0.06, oi_strict=True)
    assert 1 in hits
    casc["oi_chg_4h"][ti, 1] = -0.01
    hits = cascade_candidates(casc, ti, drop_thresh=0.06, oi_strict=True)
    assert 1 not in hits


def test_dvol_gate_and_basis_weights(market):
    assert dvol_gate_ok(50.0, 0.4) is True
    assert dvol_gate_ok(80.0, 0.4) is False
    assert dvol_gate_ok(50.0, 0.9) is False
    ind = build_basis_indicators(market)
    ti = market.n_t - 1
    # Ensure ADV eligibility on the fixture universe.
    market.adv30[ti, :] = 20_000_000.0
    weights = basis_target_weights(market, ind, ti, top_k=5)
    if weights:
        assert abs(sum(abs(w) for w in weights.values()) - 1.0) < 1e-9
        assert abs(sum(weights.values())) < 1e-9


def test_v4_top2_and_signal_builder(market):
    features = build_feature_frame(market)
    regime = build_regime_frame(market)
    pred = V4Predictor().predict_frame(features)
    ranked = add_causal_top2_thresholds(pred)
    assert ranked["pass_top2"].any()
    market.adv30[:, :] = 20_000_000.0
    features["adv_30d"] = 20_000_000.0
    sigs = build_v4_signals(pred, regime, features, market)
    assert isinstance(sigs, dict)
    for rows in sigs.values():
        assert len(rows) <= 2
        for row in rows:
            assert row[2] in (-1, 1)
