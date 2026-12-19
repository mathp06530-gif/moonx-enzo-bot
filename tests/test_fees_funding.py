from superfusion.constants import FEE_RT_1X, FEE_RT_2X
from superfusion.paper.fees import funding_pnl, half_fee, leg_fee, round_trip_fee


def test_moonx_fee_round_trip_and_stress():
    assert round_trip_fee(1) == FEE_RT_1X == 0.0014
    assert round_trip_fee(2) == FEE_RT_2X == 0.0028
    assert half_fee(FEE_RT_1X) == 0.0007
    assert abs(leg_fee(10_000, FEE_RT_1X) - 7.0) < 1e-12
    assert abs(leg_fee(10_000, FEE_RT_1X) * 2 - 14.0) < 1e-12


def test_funding_sign_long_pays_short_receives():
    assert funding_pnl(1, 1000.0, 0.0001) == -0.1
    assert funding_pnl(-1, 1000.0, 0.0001) == 0.1
    assert funding_pnl(1, 1000.0, -0.0002) == 0.2
