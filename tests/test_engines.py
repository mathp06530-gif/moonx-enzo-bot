import pytest

from superfusion.engines.basis_carry import basis_target_weights, build_basis_indicators, dvol_gate_ok
from superfusion.engines.cascade import build_cascade_arrays, cascade_candidates
from superfusion.engines.features import FEAT_14D_A, build_feature_frame, build_regime_frame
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
    untrained = V4Predictor()
    with pytest.raises(RuntimeError, match="not trained"):
        untrained.predict_frame(features)
    predictor = V4Predictor()
    predictor.train_causal(features)
    pred = predictor.predict_frame(features)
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


def test_v4_forty_feature_ensemble_and_causal_tau(market):
    assert len(FEAT_14D_A) == 40
    features = build_feature_frame(market)
    for col in FEAT_14D_A:
        assert col in features.columns
    # Taker features stay usable even when some rows are NaN.
    assert features["pct_mom_acc_3_7"].notna().any()
    predictor = V4Predictor()
    predictor.train_causal(features)
    assert predictor.is_trained
    pred = predictor.predict_frame(features)
    assert pred["p_score"].between(0.0, 1.0).all()
    assert ((pred["conf"] - (pred["p_score"] - 0.5).abs()).abs() < 1e-12).all()
    ranked = add_causal_top2_thresholds(pred)
    warmed = ranked[ranked["tau_top2"] < float("inf")]
    assert not warmed.empty
    # Causal tau is the 98th percentile of prior confs, so some later bars clear it.
    assert (warmed["conf"] >= warmed["tau_top2"]).any()
    assert warmed["pass_top2"].any()
    # Current-bar confs must not enter the threshold used for that same bar.
    sample_ts = int(warmed["entry_open_ms"].iloc[len(warmed) // 2])
    prior = ranked.loc[ranked["entry_open_ms"] < sample_ts, "conf"].to_numpy()
    tau = float(ranked.loc[ranked["entry_open_ms"] == sample_ts, "tau_top2"].iloc[0])
    assert tau <= float(prior.max()) + 1e-12
