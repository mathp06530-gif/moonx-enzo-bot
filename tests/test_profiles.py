from superfusion.profiles import PROFILES, get_profile, resolve_sleeve_l_cap


def test_verified_profiles_exist_and_weights_sum_to_one():
    expected = {
        "SF_60V4_40Casc",
        "SF_50Hedge75_25Casc_25BC",
        "SF_50V4_25Casc_25BC",
        "SF_50V4_25Casc_25BC_L150",
        "SF5_45V4_25Casc_15BC_15VRP_L150",
        "SF5_Asym_V4_5x_Casc_45x_VRP_45x",
        "SF5_45H75_25Casc_15BC_15VRP",
        "V7_SF8_SplitH75_25_B",
    }
    assert set(PROFILES) == expected
    for name in expected:
        p = get_profile(name)
        assert abs(sum(s.weight for s in p.sleeves) - 1.0) < 1e-12
    assert get_profile("SF_50V4_25Casc_25BC_L150").lev_mult == 1.5
    assert get_profile("SF5_45V4_25Casc_15BC_15VRP_L150").lev_mult == 1.5


def test_asymmetric_per_sleeve_leverage_overrides():
    profile = get_profile("SF5_Asym_V4_5x_Casc_45x_VRP_45x")
    caps = {s.key: resolve_sleeve_l_cap(s, profile.lev_mult) for s in profile.sleeves}
    assert caps["V4"] == 5.0
    assert caps["Casc"] == 4.5
    assert caps["VRP"] == 4.5
    assert "BC" not in caps
    l150 = get_profile("SF5_45V4_25Casc_15BC_15VRP_L150")
    l150_caps = {s.key: resolve_sleeve_l_cap(s, l150.lev_mult) for s in l150.sleeves}
    assert l150_caps["V4"] == 7.5
    assert l150_caps["Casc"] == 4.5
    assert l150_caps["BC"] == 4.5
    assert l150_caps["VRP"] == 4.5
