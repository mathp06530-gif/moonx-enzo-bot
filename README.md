# Super-Fusion — PAPER TRADING only

Clean-slate rebuild of a multi-engine crypto perpetuals bot that implements the verified **Super-Fusion** architecture.

**This repository is STRICTLY PAPER-TRADING ONLY.** `PAPER_ONLY = True` is hard-coded. The bot never places live orders on MoonX, Binance, or any other exchange. All CLI output, logs, and state files are labeled `PAPER TRADING`.

---

## English quickstart

```bash
python -m pip install -e ".[dev]"
superfusion --fixture init
superfusion --fixture step
superfusion status
superfusion report --html
superfusion serve --port 8080
```

Default profile: `SF_60V4_40Casc`. Default paper capital: `346` EUR.

```bash
superfusion --profile SF_50Hedge75_25Casc_25BC --capital 125000 init
superfusion step
superfusion backtest-check
```

### Verified profiles

| Profile | Mix | Verified study notes |
| --- | --- | --- |
| `SF_60V4_40Casc` *(default)* | 60% V4_PAAllW + 40% Cascade_Drop6_PAAllW_3x | 4.5Y #1: 13.20M EUR on 125k, +14.36%/mo OOS, 26/30 green months, OOS DD -46.6%, 4.5Y DD -53.8%. Two sleeves, usable at 246 EUR. |
| `SF_50Hedge75_25Casc_25BC` | 50% V4 HedgeBTC 75% + 25% Cascade + 25% BasisCarry | Best full-cycle risk/reward: +11.93%/mo OOS, OOS DD -33.5%, 4.5Y DD -38.4%, 26/30 green months. |
| `SF_50V4_25Casc_25BC` | 50% V4 + 25% Cascade + 25% BasisCarry | Balanced 1.0x: +13.84%/mo OOS, DD -41.6% OOS / -42.0% 4.5Y. |
| `SF_50V4_25Casc_25BC_L150` | Same mix at 1.50x | Aggressive verified ceiling: +18.63%/mo OOS, 246 → 38,626 EUR, OOS DD -58.2%, 4.5Y DD -81.0%. |
| `SF5_45V4_25Casc_15BC_15VRP_L150` | 45% V4 + 25% Cascade + 15% BasisCarry + 15% VRP_AltBeta | Uniform 1.50x scaling across the 5-engine mix. |
| `SF5_Asym_V4_5x_Casc_45x_VRP_45x` | 45% V4 (`l_cap=5.0`) + 30% Cascade (`l_cap=4.5`) + 25% VRP (`l_cap=4.5`) | Per-sleeve asymmetric leverage, zero BasisCarry. |
| `SF5_45H75_25Casc_15BC_15VRP` | 45% HedgeBTC75 + 25% Cascade + 15% BasisCarry + 15% VRP | 1.0x ultra-stable 5-engine mix. |

These figures come from the locked Super-Fusion study. Paper results on live public data will differ.

### 4H schedule

Run a few minutes after each 4H close (00:05, 04:05, 08:05, 12:05, 16:05, 20:05 UTC):

```cron
5 0,4,8,12,16,20 * * * cd /path/to/moonx-enzo-bot && superfusion step
```

`superfusion step` is idempotent: a bar already stored in `state/paper_state.json` is not processed twice.

### GitHub Actions 4H live paper runner

`.github/workflows/paper-live-4h.yml` runs at minute 5 of every 4H UTC close and on `workflow_dispatch`. It needs no secrets, restores `data/cache` from the previous run, fetches only newly closed public bars with geo-resilient fallbacks (Binance FAPI, Gate.io, OKX, KuCoin, Deribit DVOL), steps the three SF5 profiles from `346.00 €`, and publishes `state.json`, `paper_live_state.json`, and the trained `v4_ensemble.joblib` to the `paper-live-state` branch only. The first run after a cache miss still downloads full history. After each closed 4H bar the runner causally trains or reloads the V4 `LogReg + Ridge + LightGBM` ensemble, writes a `top2_radar` block (`model_mode=ml_ensemble`, `is_trained=true`, live `conf` scores, 180-day `tau_top2`, and the Top 8 candidates) into `paper_live_state.json`, and prints a Top 5 summary to the Actions log. A silent 7D BTC-residual fallback is refused.

```bash
python scripts/run_paper_live_4h.py --state-dir paper_live --cache-dir data/cache
python scripts/run_paper_live_4h.py --state-dir paper_live --cache-dir data/cache --reset-state
```

`workflow_dispatch` accepts `reset_state=true` to wipe prior paper-live state and start all three profiles cleanly at `346.00 €`.

Scheduled workflows start after this workflow is on the default branch.

### Engines

- **Sniper V4 14D**: causal 40-feature (`FEAT_14D_A`) 3-model ensemble (LogisticRegression + Ridge + LightGBM), 85-bar purged binary 14D target, causal 180-day Top-2 `tau_top2`, optional BTC hedge 0/50/75%, 4H stops and isolated-margin liquidation checks. Trained bundles are cached in `data/cache/`, persisted as `v4_ensemble.joblib` on `paper-live-state`, and retrained weekly. Live scoring requires `is_trained == True`.
- **Cascade Drop6 OIFlush 24h 3x**: 4H drop `<= -6%`, OI `< -2%` and volume `> 2.0x` 7D median, 24h hold, idle-cash parking.
- **BasisCarry 7D DVOL gate 3x**: dollar-neutral inverse-ATR Top-5, DVOL `<= 75` and BTC 7D RV `<= 0.85`.
- **VRP_AltBeta_Short_3x**: causal 14D VRP (`DVOL - RV_14d_ann`) and BTC 72h return gate, short the top-2 highest 30d-beta alts paired 1:1 with long BTC, 7-day hold, idle-cash parking.
- **Idle cash**: PAAllW map when a CSV is attached, otherwise a configurable cash-proxy daily return.

### Dashboard

`superfusion report --html` writes `reports/paper_dashboard.html`. `superfusion serve --port 8080` regenerates that file and serves it at `http://127.0.0.1:8080`. The page uses Tailwind, Chart.js, and Lucide from CDNs, and the KPI cards plus tables remain readable offline.

Fees: MoonX taker `0.14%` round-trip (`0.28%` with `--fee-stress 2`). Funding is applied on 8H bars. Capacity caps default to 5% ADV and 25% of the 4H bar.

---

## Démarrage rapide (français)

```bash
python -m pip install -e ".[dev]"
superfusion --fixture init
superfusion --fixture step
superfusion status
superfusion report --html
superfusion serve --port 8080
```

Le bot est **uniquement en PAPER TRADING**. Aucun ordre réel n'est envoyé. Le profil par défaut est `SF_60V4_40Casc` avec `346` EUR de capital papier.

Planification 4H (UTC), quelques minutes après la clôture :

```cron
5 0,4,8,12,16,20 * * * cd /chemin/vers/moonx-enzo-bot && superfusion step
```

Commandes : `init`, `step`, `status`, `report --html`, `serve --port 8080`, `backtest-check`.

Les sept profils vérifiés sont listés dans le tableau ci-dessus. Les fichiers d'état (`state/paper_state.json`, grand livre, courbe d'equity) sont marqués `PAPER TRADING`.
