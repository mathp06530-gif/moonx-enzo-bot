"""Self-contained dark-mode HTML report for PAPER TRADING state."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from superfusion.constants import PAPER_TRADING_LABEL
from superfusion.paper.metrics import summarize_paper_state
from superfusion.safety import assert_paper_only


def _svg_line(values: list[float], width: int = 860, height: int = 220, color: str = "#5eead4") -> str:
    if len(values) < 2:
        return f'<svg width="{width}" height="{height}"></svg>'
    vmin, vmax = min(values), max(values)
    span = max(vmax - vmin, 1e-9)
    pts = []
    for i, v in enumerate(values):
        x = 8 + (width - 16) * i / (len(values) - 1)
        y = height - 12 - (height - 24) * (v - vmin) / span
        pts.append(f"{x:.1f},{y:.1f}")
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="PAPER TRADING series">'
        f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{" ".join(pts)}" /></svg>'
    )


def render_html(state: dict[str, Any]) -> str:
    assert_paper_only()
    summary = summarize_paper_state(state)
    equity = [float(x["equity"]) for x in state.get("equity_history") or []]
    peak = []
    run = summary["initial_capital"]
    dd = []
    for v in equity:
        run = max(run, v)
        peak.append(run)
        dd.append(v / run - 1.0 if run else 0.0)
    pos_rows = []
    for p in summary["open_positions"]:
        pos_rows.append(
            "<tr>"
            f"<td>{html.escape(str(p.get('sleeve', '')))}</td>"
            f"<td>{html.escape(str(p.get('sym', '')))}</td>"
            f"<td>{html.escape(str(p.get('dir', '')))}</td>"
            f"<td>{float(p.get('lev', 0.0)):.2f}</td>"
            f"<td>{float(p.get('margin', 0.0)):.2f}</td>"
            f"<td>{float(p.get('notional', p.get('notional_1', 0.0))):.2f}</td>"
            "</tr>"
        )
    month_rows = "".join(
        f"<tr><td>{html.escape(m)}</td><td>{v:+.2f}%</td></tr>" for m, v in summary["monthly_returns"]
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{PAPER_TRADING_LABEL} Super-Fusion Dashboard</title>
  <style>
    body {{ margin: 0; font-family: ui-sans-serif, system-ui, sans-serif; background: #0b1220; color: #e5eefc; }}
    header {{ padding: 24px 28px; border-bottom: 1px solid #1f2a44; }}
    .badge {{ display: inline-block; background: #134e4a; color: #99f6e4; padding: 4px 10px; border-radius: 999px; font-weight: 700; }}
    main {{ padding: 24px 28px; display: grid; gap: 18px; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; }}
    .card {{ background: #121a2b; border: 1px solid #22304d; border-radius: 12px; padding: 14px; }}
    .card .k {{ color: #93a4c3; font-size: 12px; text-transform: uppercase; }}
    .card .v {{ font-size: 22px; margin-top: 6px; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #22304d; }}
    h2 {{ margin: 0 0 10px; font-size: 16px; }}
  </style>
</head>
<body>
  <header>
    <div class="badge">{PAPER_TRADING_LABEL}</div>
    <h1>Super-Fusion {html.escape(str(summary.get("profile") or ""))}</h1>
    <p>Simulated fills only. Live order execution is disabled.</p>
  </header>
  <main>
    <section class="cards">
      <div class="card"><div class="k">Equity (EUR)</div><div class="v">{summary["equity"]:.2f}</div></div>
      <div class="card"><div class="k">Start capital</div><div class="v">{summary["initial_capital"]:.2f}</div></div>
      <div class="card"><div class="k">Max drawdown</div><div class="v">{summary["max_drawdown"]*100:.2f}%</div></div>
      <div class="card"><div class="k">Liquidations</div><div class="v">{summary["n_liq"]}</div></div>
      <div class="card"><div class="k">Closed trades</div><div class="v">{summary["n_trades"]}</div></div>
      <div class="card"><div class="k">Green months</div><div class="v">{summary["green_months"]}/{summary["n_months"]}</div></div>
    </section>
    <section class="card"><h2>Equity curve</h2>{_svg_line(equity)}</section>
    <section class="card"><h2>Drawdown</h2>{_svg_line(dd, color="#fb7185")}</section>
    <section class="card"><h2>Open paper positions</h2>
      <table><thead><tr><th>Sleeve</th><th>Symbol</th><th>Dir</th><th>Lev</th><th>Margin</th><th>Notional</th></tr></thead>
      <tbody>{''.join(pos_rows) or '<tr><td colspan="6">No open paper positions</td></tr>'}</tbody></table>
    </section>
    <section class="card"><h2>Monthly returns</h2>
      <table><thead><tr><th>Month</th><th>Return</th></tr></thead>
      <tbody>{month_rows or '<tr><td colspan="2">No monthly history yet</td></tr>'}</tbody></table>
    </section>
  </main>
</body>
</html>
"""


def write_html_report(state: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(state), encoding="utf-8")
    return path
