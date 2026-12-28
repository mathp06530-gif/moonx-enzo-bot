#!/usr/bin/env python3
"""GitHub Actions / local entrypoint for the 4H PAPER TRADING live runner."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from superfusion.constants import PAPER_ONLY, PAPER_TRADING_LABEL  # noqa: E402
from superfusion.live.bars import assert_last_bar_matches_latest_closed  # noqa: E402
from superfusion.live.radar import format_top2_radar_summary  # noqa: E402
from superfusion.live.runner import run_paper_live_step  # noqa: E402
from superfusion.safety import assert_paper_only  # noqa: E402


def main() -> int:
    assert_paper_only()
    parser = argparse.ArgumentParser(description=f"{PAPER_TRADING_LABEL} 4H live paper step")
    parser.add_argument("--state-dir", default="paper_live")
    parser.add_argument("--cache-dir", default="data/cache")
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument(
        "--reset-state",
        action="store_true",
        help="Ignore prior paper-live state and start the V7 champion cleanly at the configured live capital.",
    )
    args = parser.parse_args()
    print(f"{PAPER_TRADING_LABEL} | PAPER_ONLY={PAPER_ONLY} | reset_state={args.reset_state}")
    feed = run_paper_live_step(
        Path(args.state_dir),
        Path(args.cache_dir),
        fixture_mode=args.fixture,
        reset_state=args.reset_state,
    )
    print(f"updated_at_utc={feed['updated_at_utc']} last_bar_utc={feed['last_bar_utc']}")
    if not args.fixture:
        assert_last_bar_matches_latest_closed(feed.get("last_bar_utc"))
    for name, block in feed["profiles"].items():
        print(
            f"{name}: balance={block['current_balance_eur']:.4f} "
            f"trades={block['total_trades']} liq={block['liquidations']}"
        )
    radar = feed.get("top2_radar") or {}
    print(format_top2_radar_summary(radar))
    if radar.get("model_mode") != "ml_ensemble" or radar.get("is_trained") is not True:
        raise RuntimeError(
            "PAPER TRADING 4H runner requires model_mode=ml_ensemble and is_trained=true"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
