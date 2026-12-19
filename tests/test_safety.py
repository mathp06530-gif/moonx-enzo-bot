from pathlib import Path

import pytest

from superfusion.constants import PAPER_ONLY, PAPER_TRADING_LABEL
from superfusion.safety import (
    PaperOnlyViolation,
    assert_paper_only,
    refuse_live_execution,
    scan_source_for_live_markers,
)


def test_paper_only_lock_is_hardcoded():
    assert PAPER_ONLY is True
    assert PAPER_TRADING_LABEL == "PAPER TRADING"
    assert_paper_only()


def test_live_execution_is_refused():
    with pytest.raises(PaperOnlyViolation):
        refuse_live_execution("open futures position")


def test_source_tree_has_no_live_order_markers():
    hits = scan_source_for_live_markers(Path("src"))
    assert hits == []
