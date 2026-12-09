"""Écriture des CSV d'historique, sans secret."""

from bot.history import History


def test_equity_une_fois_par_heure_et_toujours_en_4h(tmp_path):
    history = History(tmp_path)
    assert history.record_equity("2026-12-09T04:10:00Z", 18, 7.5, 10.25, 0.2, 9, four_hour=False)
    assert history.record_equity("2026-12-09T04:40:00Z", 18, 7.5, 10.25, 0.2, 9, four_hour=False) is False
    assert history.record_equity("2026-12-09T04:05:00Z", 18.1, 7.4, 10.25, 0.3, 9, four_hour=True)
    text = (tmp_path / "equity.csv").read_text(encoding="utf-8")
    assert text.startswith("horodatage_utc,capital_total,solde_dispo_futures,marge_engagee,pnl_latent,nb_positions\n")
    assert text.count("\n") == 3
    assert "token=" not in text


def test_trade_ouvert_puis_ferme_et_ordre(tmp_path):
    history = History(tmp_path)
    history.upsert_open_trade(
        {
            "position_id": "abc",
            "crypto": "ETH",
            "sens": "short",
            "ouverture_utc": "2026-12-08T21:20:52Z",
            "prix_entree": 1432.82,
            "levier": 4,
            "marge": 1.25,
            "notionnel": 5,
            "sl_initial": 1627.33,
            "risque_usdt": 0.68,
            "d_pct": 13.58,
        }
    )
    history.upsert_open_trade({"position_id": "abc", "crypto": "ETH"})
    history.complete_trade("abc", "2026-12-09T04:00:00Z", 1400, "Stop", 0.4, fees=None)
    history.record_order("2026-12-08T21:20:52Z", "ETH", "ouverture", 1432.82, "OK")
    history.record_partial_exit(
        "abc", "ETH", "short", "2026-12-08T21:20:52Z", 1400, "2026-12-09T01:00:00Z", 0.3, None, 2.5
    )
    trades = (tmp_path / "trades.csv").read_text(encoding="utf-8")
    assert sum(1 for line in trades.splitlines() if line.startswith("abc,")) == 1
    assert "TP partiel" in trades
    assert "Stop" in trades
    assert "6.65" in trades or "6.6" in trades
    orders = (tmp_path / "orders.csv").read_text(encoding="utf-8")
    assert "ouverture" in orders
    assert "mcp_" not in orders


def test_repli_des_positions_connues_sans_doublon(tmp_path):
    history = History(tmp_path)
    state = {
        "BTC": {
            "positionId": "id-btc",
            "side": "short",
            "entry": 100.0,
            "D": 0.1,
            "sl": 114.0,
            "leverage": 4,
            "margin": 1.25,
            "notional": 5.0,
            "opened_at": "2026-12-08T21:20:51Z",
        }
    }
    history.backfill_open_shorts(state)
    history.backfill_open_shorts(state)
    trades = (tmp_path / "trades.csv").read_text(encoding="utf-8").strip().splitlines()
    orders = (tmp_path / "orders.csv").read_text(encoding="utf-8").strip().splitlines()
    equity = (tmp_path / "equity.csv").read_text(encoding="utf-8")
    assert len(trades) == 2
    assert len(orders) == 3
    assert equity.count("2026-12-08T21:21:00Z") == 1
    assert "17.9482" in equity
    assert "token=" not in equity + trades[-1] + orders[-1]
