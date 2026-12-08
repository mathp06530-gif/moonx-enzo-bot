"""EMA amorcée par la SMA, ATR de Wilder."""

import pytest

from bot.indicators import atr_wilder, ema_last, ema_series


def test_ema_constante():
    assert ema_last([10.0] * 30, 5) == pytest.approx(10.0)


def test_ema_amorce_sma_puis_alpha():
    # Période 3 : SMA(1, 2, 3) = 2. alpha = 2/4 = 0,5. Suite : 0,5*6 + 0,5*2 = 4.
    series = ema_series([1.0, 2.0, 3.0, 6.0], 3)
    assert series[:2] == [None, None]
    assert series[2] == pytest.approx(2.0)
    assert series[3] == pytest.approx(4.0)


def test_ema_refuse_une_serie_trop_courte():
    with pytest.raises(ValueError):
        ema_last([1.0, 2.0], 50)


def test_atr_wilder_periode_2():
    # TR : 2, 2, 3. Première ATR = moyenne des 2 premiers = 2, puis (2 * 1 + 3) / 2 = 2,5.
    closes = [10.0, 10.0, 10.0, 12.0]
    highs = [11.0, 11.0, 11.0, 13.0]
    lows = [9.0, 9.0, 9.0, 11.0]
    assert atr_wilder(highs, lows, closes, period=2) == pytest.approx(2.5)


def test_atr20_sur_serie_plate_puis_un_mouvement():
    closes = [100.0] * 21
    highs = [101.0] * 21
    lows = [99.0] * 21
    # 20 true ranges de 2, ATR = 2.
    assert atr_wilder(highs, lows, closes, period=20) == pytest.approx(2.0)
