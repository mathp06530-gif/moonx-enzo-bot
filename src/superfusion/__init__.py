"""Super-Fusion PAPER TRADING bot. Live order execution is permanently disabled."""

from superfusion.constants import PAPER_ONLY, PAPER_TRADING_LABEL
from superfusion.safety import assert_paper_only

assert_paper_only()

__all__ = ["PAPER_ONLY", "PAPER_TRADING_LABEL", "assert_paper_only"]
__version__ = "1.0.0"
