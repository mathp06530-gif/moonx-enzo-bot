from bot.safety_check import assess_stop, exit_was_stop, prices_match


def test_stop_ok_manquant_ou_different():
    assert assess_stop(92, 92, [], True).status == "ok"
    assert assess_stop(92, None, [92.05], True).status == "ok"
    assert assess_stop(92, None, [], True).status == "missing"
    mismatch = assess_stop(92, 90, [], True)
    assert mismatch.status == "mismatch"
    unknown = assess_stop(92, None, [], False)
    assert unknown.status == "unknown"


def test_tolerance_de_prix():
    assert prices_match(100, 100.05, rel_tol=0.001)
    assert prices_match(100, 101, rel_tol=0.001) is False


def test_sortie_au_stop():
    assert exit_was_stop("long", 91.8, 92, "closed") is True
    assert exit_was_stop("long", 110, 92, "closed") is False
    assert exit_was_stop("short", 108.2, 108, "closed") is True
    assert exit_was_stop("long", None, 92, "liquidated") is True
    assert exit_was_stop("long", None, 92, "closed") is None
