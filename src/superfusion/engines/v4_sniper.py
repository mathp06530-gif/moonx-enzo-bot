"""Sniper V4 14D 40-feature 3-model ensemble, Top-2 selection, and M2 regime filters."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS, MIN_ADV_USD
from superfusion.data.market import MarketData
from superfusion.engines.features import FEAT_14D_A, PURGE_BARS, build_feature_frame, build_regime_frame

RETRAIN_EVERY_MS = 90 * DAY_MS
MIN_TRAIN_ROWS = 200
ENSEMBLE_CACHE_PREFIX = "v4_ensemble_"
STABLE_ENSEMBLE_NAME = "v4_ensemble.joblib"
MODEL_MODE_ML = "ml_ensemble"
MODEL_MODE_FALLBACK = "heuristic_fallback"


def _finite_feature_matrix(frame: pd.DataFrame) -> np.ndarray:
    x = frame.reindex(columns=FEAT_14D_A).to_numpy(dtype=np.float64)
    return x


def _cutoff_date(cutoff_ms: int) -> str:
    return datetime.fromtimestamp(int(cutoff_ms) / 1000.0, tz=UTC).strftime("%Y-%m-%d")


def training_cutoff_ms(features: pd.DataFrame) -> int:
    last_open = int(features["open_time"].max())
    return last_open - PURGE_BARS * FOUR_H_MS


class V4Predictor:
    """Causal 40-feature 3-model ensemble: LogisticRegression + Ridge + LightGBM."""

    def __init__(self) -> None:
        self.imputer = None
        self.scaler = None
        self.lr = None
        self.ridge = None
        self.lgb = None
        self.cutoff_ms: int | None = None
        self.model = None  # backward-compatible alias; ensemble uses the three heads

    @property
    def is_trained(self) -> bool:
        return self.imputer is not None and self.lr is not None and self.ridge is not None and self.lgb is not None

    def load_predictions(self, path: str | Path) -> pd.DataFrame:
        path = Path(path)
        if path.suffix == ".parquet":
            df = pd.read_parquet(path)
        else:
            df = pd.read_csv(path)
        return self._normalize_pred(df)

    def load_model(self, path: str | Path) -> None:
        import joblib

        path = Path(path)
        try:
            bundle = joblib.load(path)
        except Exception:
            import pickle

            with path.open("rb") as handle:
                bundle = pickle.load(handle)
        if not isinstance(bundle, dict):
            raise ValueError(f"V4 ensemble artifact is not a dict bundle: {path}")
        self._apply_bundle(bundle)

    def save_model(self, path: str | Path) -> None:
        import joblib

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self._bundle(), path)

    def _bundle(self) -> dict:
        return {
            "feature_cols": list(FEAT_14D_A),
            "cutoff_ms": self.cutoff_ms,
            "imputer": self.imputer,
            "scaler": self.scaler,
            "lr": self.lr,
            "ridge": self.ridge,
            "lgb": self.lgb,
        }

    def _apply_bundle(self, bundle: dict) -> None:
        cols = list(bundle.get("feature_cols") or bundle.get("feat_cols") or [])
        if cols and cols != list(FEAT_14D_A):
            raise ValueError("Cached V4 ensemble feature columns do not match FEAT_14D_A")
        self.imputer = bundle["imputer"]
        self.scaler = bundle["scaler"]
        self.lr = bundle["lr"]
        self.ridge = bundle["ridge"]
        self.lgb = bundle.get("lgb", bundle.get("lgbm"))
        self.cutoff_ms = bundle.get("cutoff_ms")
        self.model = self.lgb
        if not self.is_trained:
            raise ValueError("V4 ensemble bundle is missing LogisticRegression, Ridge, or LightGBM")

    def _prepare_train(self, features: pd.DataFrame) -> tuple[pd.DataFrame, int]:
        cutoff = training_cutoff_ms(features)
        train = features[features["open_time"] <= cutoff].copy()
        fwd = train["fwd_ret_14D"] if "fwd_ret_14D" in train.columns else train["fwd_14d"]
        valid = fwd.notna() & (fwd != 0.0)
        train = train.loc[valid].copy()
        train["y"] = (fwd.loc[valid] > 0.0).astype(int)
        return train, cutoff

    def train_causal(self, features: pd.DataFrame, model_path: str | Path | None = None) -> None:
        from lightgbm import LGBMClassifier
        from sklearn.impute import SimpleImputer
        from sklearn.linear_model import LogisticRegression, Ridge
        from sklearn.preprocessing import StandardScaler

        train, cutoff = self._prepare_train(features)
        if len(train) < MIN_TRAIN_ROWS:
            self.imputer = self.scaler = self.lr = self.ridge = self.lgb = None
            self.model = None
            raise RuntimeError(
                f"V4 ensemble training needs at least {MIN_TRAIN_ROWS} causal rows, got {len(train)}"
            )
        y = train["y"].to_numpy(dtype=np.int32)
        if len(np.unique(y)) < 2:
            self.imputer = self.scaler = self.lr = self.ridge = self.lgb = None
            self.model = None
            raise RuntimeError("V4 ensemble training labels must contain both classes")
        x_raw = _finite_feature_matrix(train)
        imputer = SimpleImputer(strategy="median", keep_empty_features=True)
        x_imp = imputer.fit_transform(x_raw)
        x_imp = np.where(np.isfinite(x_imp), x_imp, 0.0)
        scaler = StandardScaler()
        x_scaled = np.clip(scaler.fit_transform(x_imp), -5.0, 5.0)
        lr = LogisticRegression(C=0.05, max_iter=500, random_state=42)
        lr.fit(x_scaled, y)
        ridge = Ridge(alpha=100.0, random_state=42)
        ridge.fit(x_scaled, y.astype(np.float64))
        lgb = LGBMClassifier(
            n_estimators=250,
            learning_rate=0.03,
            num_leaves=15,
            min_child_samples=100,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.7,
            reg_alpha=1.0,
            reg_lambda=5.0,
            random_state=42,
            n_jobs=2,
            verbose=-1,
        )
        lgb.fit(x_imp, y)
        self.imputer = imputer
        self.scaler = scaler
        self.lr = lr
        self.ridge = ridge
        self.lgb = lgb
        self.cutoff_ms = cutoff
        self.model = lgb
        if model_path:
            self.save_model(model_path)
        print(
            "PAPER TRADING V4 ensemble trained "
            f"rows={len(train)} cutoff_ms={cutoff} features={len(FEAT_14D_A)}",
            flush=True,
        )

    def _score_proba(self, features: pd.DataFrame) -> np.ndarray:
        x_raw = _finite_feature_matrix(features)
        x_imp = self.imputer.transform(x_raw)
        x_imp = np.where(np.isfinite(x_imp), x_imp, 0.0)
        x_scaled = np.clip(self.scaler.transform(x_imp), -5.0, 5.0)
        p_lr = self.lr.predict_proba(x_scaled)[:, 1]
        p_ridge = np.clip(self.ridge.predict(x_scaled), 0.01, 0.99)
        p_lgb = self.lgb.predict_proba(x_imp)[:, 1]
        return (p_lr + p_ridge + p_lgb) / 3.0

    def predict_frame(self, features: pd.DataFrame, *, allow_fallback: bool = False) -> pd.DataFrame:
        feat = features.copy()
        if not self.is_trained:
            if not allow_fallback:
                raise RuntimeError(
                    "V4 ensemble is not trained; refusing silent 7D BTC-residual heuristic fallback"
                )
            # Research-only fallback: fade 7D residual vs BTC, mapped into a probability-like score.
            rel = feat["pct_ret_7d"].fillna(0.0) - feat["btc_pct_ret_7d"].fillna(0.0)
            score = -rel - 0.5 * feat["pct_ret_3d"].fillna(0.0)
            p_score = 1.0 / (1.0 + np.exp(-np.clip(score.to_numpy(dtype=np.float64) * 8.0, -20.0, 20.0)))
            feat["p_score"] = p_score
        else:
            feat["p_score"] = self._score_proba(feat)
        feat["pred_14d"] = feat["p_score"] - 0.5
        feat["dir"] = np.where(feat["p_score"] >= 0.5, 1, -1)
        feat["conf"] = (feat["p_score"] - 0.5).abs()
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
        if "p_score" not in out.columns and "pred_14d" in out.columns:
            out["p_score"] = np.clip(out["pred_14d"] + 0.5, 0.0, 1.0)
        if "pred_14d" not in out.columns and "conf" in out.columns and "dir" in out.columns:
            out["pred_14d"] = out["conf"] * out["dir"]
        if "dir" not in out.columns:
            if "p_score" in out.columns:
                out["dir"] = np.where(out["p_score"] >= 0.5, 1, -1)
            else:
                out["dir"] = np.where(out["pred_14d"] >= 0.0, 1, -1)
        if "conf" not in out.columns:
            if "p_score" in out.columns:
                out["conf"] = (out["p_score"] - 0.5).abs()
            else:
                out["conf"] = out["pred_14d"].abs()
        return out


def cache_path_for_cutoff(cache_dir: str | Path, cutoff_ms: int) -> Path:
    return Path(cache_dir) / f"{ENSEMBLE_CACHE_PREFIX}{_cutoff_date(cutoff_ms)}.joblib"


def _bundle_cutoff_ms(path: Path) -> int | None:
    predictor = V4Predictor()
    try:
        predictor.load_model(path)
    except Exception:
        return None
    if not predictor.is_trained or predictor.cutoff_ms is None:
        return None
    return int(predictor.cutoff_ms)


def ensemble_is_reusable(path: str | Path, cutoff_ms: int) -> bool:
    cached_cut = _bundle_cutoff_ms(Path(path))
    if cached_cut is None:
        return False
    # Retrain weekly: reuse a bundle whose cutoff is within 7 days and not in the future.
    return 0 <= (int(cutoff_ms) - cached_cut) < RETRAIN_EVERY_MS


def find_reusable_cache(cache_dir: str | Path, cutoff_ms: int) -> Path | None:
    root = Path(cache_dir)
    if not root.exists():
        return None
    exact = cache_path_for_cutoff(root, cutoff_ms)
    if exact.exists() and ensemble_is_reusable(exact, cutoff_ms):
        return exact
    best: tuple[int, Path] | None = None
    for path in list(root.glob(f"{ENSEMBLE_CACHE_PREFIX}*.joblib")) + [root / STABLE_ENSEMBLE_NAME]:
        cached_cut = _bundle_cutoff_ms(path)
        if cached_cut is None:
            continue
        if 0 <= (cutoff_ms - cached_cut) < RETRAIN_EVERY_MS:
            if best is None or cached_cut > best[0]:
                best = (cached_cut, path)
    return None if best is None else best[1]


def _persist_ensemble(predictor: V4Predictor, paths: list[Path]) -> None:
    seen: set[Path] = set()
    for path in paths:
        resolved = Path(path)
        if resolved in seen:
            continue
        seen.add(resolved)
        predictor.save_model(resolved)


def load_or_train_ensemble(
    features: pd.DataFrame,
    cache_dir: str | Path | None = None,
    model_path: str | Path | None = None,
    train_if_missing: bool = True,
    persist_paths: list[str | Path] | None = None,
    strict: bool = True,
) -> V4Predictor:
    predictor = V4Predictor()
    cutoff = training_cutoff_ms(features)
    candidates: list[Path] = []
    if model_path:
        model_file = Path(model_path)
        if model_file.exists() and model_file.suffix in {".joblib", ".pkl"}:
            try:
                probe = V4Predictor()
                probe.load_model(model_file)
            except Exception as exc:
                if strict:
                    raise RuntimeError(
                        f"V4 ensemble artifact is missing, corrupt, or unreadable: {model_file}"
                    ) from exc
            candidates.append(model_file)
        elif model_file.exists() and strict and model_file.suffix not in {".joblib", ".pkl", ".txt"}:
            raise RuntimeError(f"V4 ensemble artifact has an unsupported suffix: {model_file}")
    if cache_dir is not None:
        reusable = find_reusable_cache(cache_dir, cutoff)
        if reusable is not None:
            candidates.append(reusable)
        stable = Path(cache_dir) / STABLE_ENSEMBLE_NAME
        if stable.exists():
            candidates.append(stable)
    seen_paths: set[Path] = set()
    for path in candidates:
        path = Path(path)
        if path in seen_paths or not path.exists():
            continue
        seen_paths.add(path)
        try:
            cached_cut = _bundle_cutoff_ms(path)
            if cached_cut is None:
                predictor.load_model(path)
                if predictor.is_trained and predictor.cutoff_ms is None:
                    print(f"PAPER TRADING V4 ensemble loaded frozen bundle {path}", flush=True)
                    save_paths = []
                    if model_path and Path(model_path).suffix in {".joblib", ".pkl"}:
                        save_paths.append(Path(model_path))
                    for extra in persist_paths or []:
                        save_paths.append(Path(extra))
                    missing = [p for p in save_paths if not Path(p).exists()]
                    if missing:
                        _persist_ensemble(predictor, missing)
                    return predictor
                predictor = V4Predictor()
                continue
            if not ensemble_is_reusable(path, cutoff):
                continue
            predictor.load_model(path)
            if predictor.is_trained:
                print(
                    f"PAPER TRADING V4 ensemble loaded {path} cutoff_ms={predictor.cutoff_ms}",
                    flush=True,
                )
                save_paths: list[Path] = []
                if model_path and Path(model_path).suffix in {".joblib", ".pkl"}:
                    save_paths.append(Path(model_path))
                for extra in persist_paths or []:
                    save_paths.append(Path(extra))
                if cache_dir is not None:
                    save_paths.append(Path(cache_dir) / STABLE_ENSEMBLE_NAME)
                missing = [p for p in save_paths if not Path(p).exists()]
                if missing:
                    _persist_ensemble(predictor, missing)
                return predictor
        except Exception as exc:
            if strict and model_path and Path(path) == Path(model_path):
                raise RuntimeError(
                    f"V4 ensemble artifact is corrupt or stale-unreadable: {path}"
                ) from exc
            predictor = V4Predictor()
            continue
    if train_if_missing:
        predictor.train_causal(features)
        save_paths: list[Path] = []
        if cache_dir is not None:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            save_paths.append(cache_path_for_cutoff(cache_dir, cutoff))
            save_paths.append(Path(cache_dir) / STABLE_ENSEMBLE_NAME)
        if model_path and Path(model_path).suffix in {".joblib", ".pkl"}:
            save_paths.append(Path(model_path))
        for extra in persist_paths or []:
            save_paths.append(Path(extra))
        if save_paths:
            _persist_ensemble(predictor, save_paths)
    if not predictor.is_trained:
        raise RuntimeError(
            "V4 LogReg+Ridge+LightGBM ensemble is not trained; live scoring cannot continue"
        )
    if predictor.cutoff_ms is not None and int(predictor.cutoff_ms) > int(cutoff):
        raise RuntimeError(
            "V4 ensemble artifact is stale/leaky: "
            f"cutoff_ms={predictor.cutoff_ms} is after causal training cutoff {cutoff}"
        )
    return predictor


def add_causal_top2_thresholds(pred_df: pd.DataFrame, *, v7_parity: bool = False) -> pd.DataFrame:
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
    if v7_parity:
        # Backtest rule: trade only when conf clears the causal 180-day tau. No warmup fills.
        df["pass_top2"] = df["conf"] >= df["tau_top2"]
        return df
    df["pass_top2"] = (df["conf"] >= df["tau_top2"]) & (df["daily_conf_rank"] <= 2)
    # If the causal threshold is still warming up, keep daily Top-2 so paper trading can start.
    warm = df["tau_top2"] == float("inf")
    df.loc[warm, "pass_top2"] = df.loc[warm, "daily_conf_rank"] <= 2
    return df


def causal_top2_past_scores(pred_df: pd.DataFrame, entry_open_ms: int) -> np.ndarray:
    """Return the trailing 180-day conf buffer used to compute tau_top2 at entry_open_ms.

    The current bar is excluded, matching add_causal_top2_thresholds.
    """
    unique_ts = np.sort(pred_df["entry_open_ms"].unique())
    past_buf: list[tuple[int, np.ndarray]] = []
    target = int(entry_open_ms)
    for ts in unique_ts:
        ts_i = int(ts)
        past_buf = [(t, v) for (t, v) in past_buf if t >= ts_i - 180 * DAY_MS]
        if ts_i == target:
            if not past_buf:
                return np.array([], dtype=np.float64)
            return np.concatenate([v for _, v in past_buf]).astype(np.float64)
        if ts_i > target:
            break
        cur_vals = pred_df.loc[pred_df["entry_open_ms"] == ts, "conf"].to_numpy(dtype=np.float64)
        past_buf.append((ts_i, cur_vals))
    return np.array([], dtype=np.float64)


def build_v4_signals(
    pred_df: pd.DataFrame,
    regime: pd.DataFrame,
    features: pd.DataFrame,
    mkt: MarketData,
    min_adv_usd: float = MIN_ADV_USD,
    v7_parity: bool = False,
) -> dict[int, list[tuple]]:
    pred = add_causal_top2_thresholds(pred_df, v7_parity=v7_parity)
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
    cache_dir: str | Path | None = None,
    persist_paths: list[str | Path] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    pred, features, regime, _predictor = fit_v4_predictions(
        mkt,
        prediction_parquet=prediction_parquet,
        model_path=model_path,
        train_if_missing=train_if_missing,
        cache_dir=cache_dir,
        persist_paths=persist_paths,
    )
    return pred, features, regime


def fit_v4_predictions(
    mkt: MarketData,
    prediction_parquet: str | None = None,
    model_path: str | Path | None = None,
    train_if_missing: bool = True,
    cache_dir: str | Path | None = None,
    persist_paths: list[str | Path] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, V4Predictor]:
    features = build_feature_frame(mkt)
    regime = build_regime_frame(mkt)
    predictor = V4Predictor()
    if prediction_parquet:
        pred = predictor.load_predictions(prediction_parquet)
        predictor.model = "prediction_parquet"
    else:
        predictor = load_or_train_ensemble(
            features,
            cache_dir=cache_dir,
            model_path=model_path,
            train_if_missing=train_if_missing,
            persist_paths=persist_paths,
        )
        pred = predictor.predict_frame(features, allow_fallback=False)
        if not predictor.is_trained:
            raise RuntimeError("V4 ensemble scoring finished without a trained model")
    return pred, features, regime, predictor
