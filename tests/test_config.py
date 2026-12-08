import pytest

from bot.config import ConfigError, parse_dry_run, parse_min_notional, parse_mode


def test_dry_run_absent_veut_dire_reel():
    assert parse_dry_run(None) is False
    assert parse_dry_run("") is False
    assert parse_dry_run("false") is False
    assert parse_dry_run("true") is True
    assert parse_dry_run("oui") is True


def test_dry_run_illisible_bloque():
    with pytest.raises(ConfigError):
        parse_dry_run("peut-etre")


def test_mode_defaut_booster_et_plafond():
    assert parse_mode(None) == ("BOOSTER", 0.03)
    assert parse_mode("agressif")[1] == 0.02
    assert parse_mode("Équilibré") == ("EQUILIBRE", 0.01)
    with pytest.raises(ConfigError):
        parse_mode("yolo")


def test_minimum_configure_explicitement():
    assert parse_min_notional(None) is None
    assert parse_min_notional("") is None
    assert parse_min_notional("5") == 5
    with pytest.raises(ConfigError):
        parse_min_notional("beaucoup")
