"""Stop suiveur : il se resserre, jamais l'inverse, et un échec garde l'ancien prix."""

from bot.trailing import kept_stop, plan_trail, safety_action


def test_short_se_resserre_et_long_aussi():
    short = plan_trail("short", entry=100, current_sl=110, atr=2, closes=[90])
    assert short.best == 90
    assert short.proposed_sl == 98

    long = plan_trail("long", entry=100, current_sl=90, atr=2, closes=[120])
    assert long.best == 120
    assert long.proposed_sl == 112


def test_le_stop_ne_recule_jamais():
    short = plan_trail("short", entry=100, current_sl=100, atr=2, closes=[100])
    assert short.proposed_sl is None
    assert short.best == 100

    long = plan_trail("long", entry=100, current_sl=95, atr=2, closes=[90])
    # candidat = 100 − 8 = 92, sous le stop 95 : on ne le baisse pas.
    assert long.best == 100
    assert long.proposed_sl is None


def test_amelioration_trop_petite_non_envoyee():
    # (100 − 99,95) / 100 = 0,05 % < 0,1 %.
    plan = plan_trail("short", entry=95.95, current_sl=100, atr=1, closes=[])
    assert plan.proposed_sl is None


def test_echec_garde_lancien_stop():
    assert kept_stop(110, 98, sent=False, confirmed=False) == 110
    assert kept_stop(110, 98, sent=True, confirmed=False) == 110
    assert kept_stop(110, 98, sent=True, confirmed=True) == 98


def test_controle_utilise_le_sl_suivi_pas_le_stop_initial():
    # SL suivi 100, stop initial plus loin ignoré par la fonction : seul le suivi est comparé.
    assert safety_action("short", recorded_sl=100, observed=[100]) == "ok"
    assert safety_action("short", recorded_sl=100, observed=[120]) == "replace"
    assert safety_action("short", recorded_sl=100, observed=[90]) == "adopt"
    assert safety_action("long", recorded_sl=100, observed=[80]) == "replace"
    assert safety_action("long", recorded_sl=100, observed=[110]) == "adopt"
    assert safety_action("short", recorded_sl=100, observed=[]) == "replace"
    assert safety_action("short", recorded_sl=100, observed=[100, 90]) == "ambiguous"
