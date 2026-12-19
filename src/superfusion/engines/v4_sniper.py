"""Sniper V4 14D predictor, Top-2 selection, and M2 regime filters."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS, MIN_ADV_USD
from superfusion.data.market import MarketData
from superfusion.engines.features import FEATURE_COLS, build_feature_frame, build_regime_frame


class V4Predictor:
    """LightGBM 14D predictor. Loads a parquet/model or trains causally."""

    def __init__(self) -> None:
        self.model = None

    def load_predictions(self, path: str | Path) -> pd.DataFrame:
        path = Path(path)
        if path.suffix == ".parquet":
            df = pd.read_parquet(path)
        else:
            df = pd.read_csv(path)
        return self._normalize_pred(df)

    def load_model(self, path: str | Path) -> None:
        import lightgbm as lgb

        self.model = lgb.Booster(model_file=str(path))

    def train_causal(self, features: pd.DataFrame, model_path: str | Path | None = None) -> None:
        import lightgbm as lgb

        train = features.dropna(subset=FEATURE_COLS + ["fwd_14d"]).copy()
        if len(train) < 200:
            self.model = None
            return
        # Causal: drop the last 14 days so labels are fully realized.
        cutoff = int(train["open_time"].max()) - 14 * DAY_MS
        train = train[train["open_time"] <= cutoff]
        if len(train) < 200:
            self.model = None
            return
        dtrain = lgb.Dataset(train[FEATURE_COLS], label=train["fwd_14d"])
        params = {
            "objective": "regression",
            "learning_rate": 0.05,
            "num_leaves": 31,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 1,
            "verbosity": -1,
            "seed": 42,
        }
        self.model = lgb.train(params, dtrain, num_boost_round=120)
        if model_path:
            Path(model_path).parent.mkdir(parents=True, exist_ok=True)
            self.model.save_model(str(model_path))

    def predict_frame(self, features: pd.DataFrame) -> pd.DataFrame:
        feat = features.copy()
        if self.model is None:
            # Causal fallback: negative 7D residual vs BTC as a short-biased score.
            score = -feat["rel_btc_7d"].fillna(0.0) - 0.5 * feat["ret_3d"].fillna(0.0)
            feat["pred_14d"] = score
        else:
            x = feat[FEATURE_COLS].fillna(0.0)
            feat["pred_14d"] = self.model.predict(x)
        feat["dir"] = np.where(feat["pred_14d"] >= 0.0, 1, -1)
        feat["conf"] = feat["pred_14d"].abs()
        return self._normalize_pred(feat)

    @staticmethod
    def _normalize_pred(df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        if "entry_open_ms" not in out.columns:
            if "open_time" in out.columns:
                # Predictions computed on a closed bar are entered at the next 4H open.
                out["entry_open_ms"] = out["open_time"].astype(np.int64) + FOUR_H_MS
            else:
                raise ValueError("prediction frame needs entry_open_ms or open_time")
        if "pred_14d" not in out.columns and "conf" in out.columns and "dir" in out.columns:
            out["pred_14d"] = out["conf"] * out["dir"]
        if "dir" not in out.columns:
            out["dir"] = np.where(out["pred_14d"] >= 0.0, 1, -1)
        if "conf" not in out.columns:
            out["conf"] = out["pred_14d"].abs()
        return out


def add_causal_top2_thresholds(pred_df: pd.DataFrame) -> pd.DataFrame:
    unique_ts = np.sort(pred_df["entry_open_ms"].unique())
    past_buf: list[tuple[int, np.ndarray]] = []
    tau_map: dict[int, float] = {}
    for ts in unique_ts:
        past_buf = [(t, v) for (t, v) in past_buf if t >= ts - 180 * DAY_MS]
        if len(past_buf) >= 30:
            arr = np.concatenate([v for _, v in past_buf])
            tau_map[int(ts)] = float(np.quantile(arr, 0.98))
        else:
            tau_map[int(ts)] = float("inf")
        cur_vals = pred_df.loc[pred_df["entry_open_ms"] == ts, "conf"].values
        past_buf.append((int(ts), cur_vals))
    df = pred_df.copy()
    df["tau_top2"] = df["entry_open_ms"].map(tau_map)
    df["daily_conf_rank"] = df.groupby("entry_open_ms")["conf"].rank(ascending=False, method="first")
    df["pass_top2"] = (df["conf"] >= df["tau_top2"]) & (df["daily_conf_rank"] <= 2)
    # If the causal threshold is still warming up, keep daily Top-2 so paper trading can start.
    warm = df["tau_top2"] == float("inf")
    df.loc[warm, "pass_top2"] = df.loc[warm, "daily_conf_rank"] <= 2
    return df


def build_v4_signals(
    pred_df: pd.DataFrame,
    regime: pd.DataFrame,
    features: pd.DataFrame,
    mkt: MarketData,
    min_adv_usd: float = MIN_ADV_USD,
) -> dict[int, list[tuple]]:
    pred = add_causal_top2_thresholds(pred_df)
    feat = features.copy()
    feat["entry_open_ms"] = feat["open_time"].astype(np.int64) + FOUR_H_MS
    feat_cols = ["entry_open_ms", "symbol", "atr14_pct", "adv_30d"]
    merged = pred.merge(feat[feat_cols], on=["entry_open_ms", "symbol"], how="left", suffixes=("", "_feat"))
    regime = regime.copy()
    regime["entry_open_ms"] = regime["open_time"].astype(np.int64) + FOUR_H_MS
    regime_cols = [
        "entry_open_ms",
        "btc_close",
        "btc_sma200",
        "btc_ema20",
        "btc_ret_7d",
        "btc_ret_14d",
        "alt_breadth50",
        "btc_atr14_pct",
    ]
    merged = merged.drop(columns=[c for c in regime_cols if c != "entry_open_ms" and c in merged.columns], errors="ignore")
    merged = merged.merge(regime[regime_cols], on="entry_open_ms", how="left")
    sub = merged[merged["pass_top2"]].copy()
    if sub.empty:
        return {}

    base_bear = (sub["btc_close"] < sub["btc_sma200"]) | (sub["alt_breadth50"] < 0.40)
    is_bull = (sub["btc_close"] >= sub["btc_sma200"]) & (sub["alt_breadth50"] >= 0.40)
    fast_ok = (sub["btc_ret_7d"] < 0.07) & (sub["btc_ret_14d"] < 0.10) & (sub["btc_close"] < 1.03 * sub["btc_ema20"])
    allow_pure_short = base_bear & fast_ok
    allow_pure_long = is_bull
    pure_short = (sub["dir"] == -1) & allow_pure_short
    pure_long = (sub["dir"] == 1) & allow_pure_long
    pair_short = (sub["dir"] == -1) & (~allow_pure_short) & (sub["symbol"] != "BTCUSDT")
    pair_long = (sub["dir"] == 1) & (~allow_pure_long) & (sub["symbol"] != "BTCUSDT")
    sub = sub[pure_short | pure_long | pair_short | pair_long].copy()
    sub["is_pair"] = ~(
        ((sub["dir"] == -1) & allow_pure_short.reindex(sub.index).fillna(False))
        | ((sub["dir"] == 1) & allow_pure_long.reindex(sub.index).fillna(False))
    )
    # Recompute is_pair on the filtered frame with aligned masks.
    sub_bear = (sub["btc_close"] < sub["btc_sma200"]) | (sub["alt_breadth50"] < 0.40)
    sub_bull = (sub["btc_close"] >= sub["btc_sma200"]) & (sub["alt_breadth50"] >= 0.40)
    sub_fast = (sub["btc_ret_7d"] < 0.07) & (sub["btc_ret_14d"] < 0.10) & (sub["btc_close"] < 1.03 * sub["btc_ema20"])
    sub_ps = (sub["dir"] == -1) & sub_bear & sub_fast
    sub_pl = (sub["dir"] == 1) & sub_bull
    sub["is_pair"] = ~(sub_ps | sub_pl)
    sub = sub.sort_values(["entry_open_ms", "conf"], ascending=[True, False])

    sig_by_ms: dict[int, list[tuple]] = {}
    for ms, grp in sub.groupby("entry_open_ms", sort=False):
        rows = []
        for r in grp.itertuples(index=False):
            if r.symbol not in mkt.sym_to_idx:
                continue
            adv = float(r.adv_30d) if np.isfinite(r.adv_30d) else 0.0
            if adv < min_adv_usd:
                continue
            atr = float(r.atr14_pct) if np.isfinite(r.atr14_pct) and r.atr14_pct > 0 else 0.04
            b_atr = float(r.btc_atr14_pct) if np.isfinite(r.btc_atr14_pct) and r.btc_atr14_pct > 0 else 0.03
            rows.append(
                (
                    mkt.sym_to_idx[r.symbol],
                    r.symbol,
                    int(r.dir),
                    float(r.conf),
                    atr,
                    b_atr,
                    bool(r.is_pair),
                    adv,
                    0.04,
                )
            )
        if rows:
            sig_by_ms[int(ms)] = rows
    return sig_by_ms


def prepare_v4_predictions(
    mkt: MarketData,
    prediction_parquet: str | None = None,
    model_path: str | Path | None = None,
    train_if_missing: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    features = build_feature_frame(mkt)
    regime = build_regime_frame(mkt)
    predictor = V4Predictor()
    if prediction_parquet:
        pred = predictor.load_predictions(prediction_parquet)
    else:
        model_file = Path(model_path) if model_path else None
        if model_file and model_file.exists():
            predictor.load_model(model_file)
        elif train_if_missing:
            predictor.train_causal(features, model_path=model_file)
        pred = predictor.predict_frame(features)
    return pred, features, regime
