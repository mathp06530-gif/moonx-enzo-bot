"""Persistent PAPER TRADING state, ledger, and equity history."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from superfusion.constants import PAPER_TRADING_LABEL
from superfusion.safety import assert_paper_only


class PaperStateStore:
    def __init__(
        self,
        state_path: Path,
        trades_jsonl: Path,
        trades_csv: Path,
        equity_csv: Path,
    ) -> None:
        assert_paper_only()
        self.state_path = Path(state_path)
        self.trades_jsonl = Path(trades_jsonl)
        self.trades_csv = Path(trades_csv)
        self.equity_csv = Path(equity_csv)
        for p in (self.state_path, self.trades_jsonl, self.trades_csv, self.equity_csv):
            p.parent.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.state_path.exists()

    def load(self) -> dict[str, Any]:
        if not self.state_path.exists():
            raise FileNotFoundError(f"PAPER TRADING state missing: {self.state_path}")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        if state.get("mode") != PAPER_TRADING_LABEL:
            raise RuntimeError("State file is not labeled PAPER TRADING")
        return state

    def save(self, state: dict[str, Any]) -> None:
        assert_paper_only()
        state = dict(state)
        state["mode"] = PAPER_TRADING_LABEL
        state["paper_only"] = True
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.state_path)

    def append_trades(self, trades: list[dict[str, Any]]) -> None:
        if not trades:
            return
        with self.trades_jsonl.open("a", encoding="utf-8") as fh:
            for tr in trades:
                row = dict(tr)
                row["mode"] = PAPER_TRADING_LABEL
                fh.write(json.dumps(row, default=str) + "\n")
        write_header = not self.trades_csv.exists()
        fieldnames = [
            "mode",
            "t_ms",
            "engine",
            "sym",
            "dir",
            "lev",
            "bars_held",
            "ret_on_margin",
            "net_pnl",
            "exit_reason",
        ]
        with self.trades_csv.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            if write_header:
                writer.writeheader()
            for tr in trades:
                row = {k: tr.get(k) for k in fieldnames}
                row["mode"] = PAPER_TRADING_LABEL
                writer.writerow(row)

    def append_equity(self, ts: str, equity: float, profile: str) -> None:
        write_header = not self.equity_csv.exists()
        with self.equity_csv.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["mode", "ts", "equity", "profile"])
            if write_header:
                writer.writeheader()
            writer.writerow(
                {
                    "mode": PAPER_TRADING_LABEL,
                    "ts": ts,
                    "equity": f"{equity:.8f}",
                    "profile": profile,
                }
            )
