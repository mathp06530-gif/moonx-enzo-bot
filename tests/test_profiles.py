from superfusion.profiles import PROFILES, get_profile


def test_verified_profiles_exist_and_weights_sum_to_one():
    expected = {
        "SF_60V4_40Casc",
        "SF_50Hedge75_25Casc_25BC",
        "SF_50V4_25Casc_25BC",
        "SF_50V4_25Casc_25BC_L150",
    }
    assert set(PROFILES) == expected
    for name in expected:
        p = get_profile(name)
        assert abs(sum(s.weight for s in p.sleeves) - 1.0) < 1e-12
    assert get_profile("SF_50V4_25Casc_25BC_L150").lev_mult == 1.5
