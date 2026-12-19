from superfusion.paper.risk import (
    check_stop_and_liq,
    resolve_basis_sl_lev,
    resolve_cascade_sl_lev,
    resolve_v4_sl_lev_scaled,
)


def test_v4_l5_stop_and_leverage_parity():
    sl, lev = resolve_v4_sl_lev_scaled(5.0, 0.04)
    assert abs(sl - 0.18) < 1e-12
    assert abs(lev - min(5.0, 0.80 / 0.18)) < 1e-12
    sl_lo, _ = resolve_v4_sl_lev_scaled(5.0, 0.01)
    sl_hi, _ = resolve_v4_sl_lev_scaled(5.0, 0.10)
    assert sl_lo == 0.12
    assert sl_hi == 0.25


def test_scaled_leverage_tightens_stop_cap():
    sl, lev = resolve_v4_sl_lev_scaled(7.5, 0.04)
    assert sl <= 0.80 / 7.5 + 1e-12
    assert lev <= 7.5 + 1e-12


def test_cascade_and_basis_resolvers():
    sl, lev = resolve_cascade_sl_lev(3.0, 0.04)
    assert 0.08 <= sl <= 0.25
    assert lev <= 3.0
    sl_b, lev_b = resolve_basis_sl_lev(3.0, 0.03)
    assert sl_b >= 0.10
    assert lev_b <= 3.0


def test_long_stop_fill_and_no_liquidation_when_stop_protects():
    closed, reason, pnl = check_stop_and_liq(
        direction=1,
        entry_px=100.0,
        stop_px=92.0,
        margin=100.0,
        notional=300.0,
        entry_fee=0.21,
        funding_pnl=0.0,
        open_px=99.0,
        high_px=101.0,
        low_px=91.0,
        half_fee=0.0007,
    )
    assert closed is True
    assert reason == "SL"
    assert pnl > -100.0


def test_short_liquidation_when_stop_does_not_protect():
    closed, reason, pnl = check_stop_and_liq(
        direction=-1,
        entry_px=100.0,
        stop_px=130.0,
        margin=50.0,
        notional=400.0,
        entry_fee=0.28,
        funding_pnl=0.0,
        open_px=100.0,
        high_px=120.0,
        low_px=99.0,
        half_fee=0.0007,
    )
    assert closed is True
    assert reason == "LIQ"
    assert pnl == -50.0
