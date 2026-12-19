"""Institutional PAPER TRADING dashboard with Tailwind, Chart.js, and Lucide."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from superfusion.constants import PAPER_TRADING_LABEL
from superfusion.paper.metrics import summarize_paper_state
from superfusion.safety import assert_paper_only


def _badge(value: float, suffix: str = "%") -> str:
    cls = "text-emerald-400" if value >= 0 else "text-rose-400"
    return f'<span class="{cls}">{value:+.2f}{suffix}</span>'


def render_html(state: dict[str, Any]) -> str:
    assert_paper_only()
    summary = summarize_paper_state(state)
    pos_rows = []
    for p in summary["open_positions"]:
        pos_rows.append(
            "<tr class='border-b border-slate-800'>"
            f"<td class='px-3 py-2'>{html.escape(str(p.get('sleeve', '')))}</td>"
            f"<td class='px-3 py-2'>{html.escape(str(p.get('sym', '')))}</td>"
            f"<td class='px-3 py-2'>{html.escape(str(p.get('dir', '')))}</td>"
            f"<td class='px-3 py-2 font-mono'>{float(p.get('lev', 0.0)):.2f}</td>"
            f"<td class='px-3 py-2 font-mono'>{float(p.get('margin', 0.0)):.2f}</td>"
            f"<td class='px-3 py-2 font-mono'>{float(p.get('notional', p.get('notional_1', 0.0))):.2f}</td>"
            "</tr>"
        )
    month_rows = "".join(
        "<tr class='border-b border-slate-800'>"
        f"<td class='px-3 py-2'>{html.escape(m)}</td>"
        f"<td class='px-3 py-2 font-mono'>{_badge(v)}</td>"
        "</tr>"
        for m, v in summary["monthly_returns"]
    )
    sleeve_rows = "".join(
        "<tr class='border-b border-slate-800'>"
        f"<td class='px-3 py-2'>{html.escape(str(row['sleeve']))}</td>"
        f"<td class='px-3 py-2 font-mono'>{row['equity']:.2f}</td>"
        f"<td class='px-3 py-2 font-mono'>{row['realized_pnl']:+.2f}</td>"
        f"<td class='px-3 py-2 font-mono'>{row['n_trades']}</td>"
        f"<td class='px-3 py-2 font-mono'>{row['n_liq']}</td>"
        "</tr>"
        for row in summary["sleeve_breakdown"]
    )
    payload = {
        "labels": summary["labels"],
        "equity": summary["equity_series"],
        "underwater": [v * 100.0 for v in summary["underwater"]],
        "months": [m for m, _ in summary["monthly_returns"]],
        "monthRets": [v for _, v in summary["monthly_returns"]],
    }
    liq_cls = "text-emerald-400" if summary["n_liq"] == 0 else "text-rose-400"
    return f"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{PAPER_TRADING_LABEL} Super-Fusion Dashboard</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet" />
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.6/dist/chart.umd.min.js"></script>
  <script src="https://unpkg.com/lucide@0.469.0/dist/umd/lucide.min.js"></script>
  <style>
    body {{ margin: 0; background: #020617; color: #e2e8f0; font-family: Inter, ui-sans-serif, system-ui, sans-serif; }}
    .font-mono {{ font-family: "JetBrains Mono", ui-monospace, monospace; }}
    .card {{ background: #0f172a; border: 1px solid #1e293b; border-radius: 16px; padding: 16px; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ text-align: left; padding: 8px 12px; border-bottom: 1px solid #1e293b; }}
    .badge {{ display: inline-flex; align-items: center; gap: 6px; background: #064e3b; color: #6ee7b7; padding: 4px 10px; border-radius: 999px; font-weight: 700; letter-spacing: .04em; }}
    canvas {{ width: 100%; max-height: 280px; }}
  </style>
</head>
<body class="bg-slate-950 text-slate-100 antialiased">
  <header class="border-b border-slate-800 px-6 py-6">
    <div class="badge">PAPER TRADING ONLY</div>
    <h1 class="mt-3 text-2xl font-semibold tracking-tight">Super-Fusion {html.escape(str(summary.get("profile") or ""))}</h1>
    <p class="mt-1 text-sm text-slate-400">Simulated fills only. Live order execution is disabled. PAPER_ONLY=True.</p>
  </header>
  <main class="mx-auto grid max-w-7xl gap-5 px-6 py-6">
    <section class="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
      <div class="card"><div class="text-xs uppercase tracking-wide text-slate-400">Equity</div><div class="mt-2 font-mono text-2xl">{summary["equity"]:.2f} EUR</div></div>
      <div class="card"><div class="text-xs uppercase tracking-wide text-slate-400">Monthly CAGR</div><div class="mt-2 font-mono text-2xl">{summary["monthly_cagr"]*100:+.2f}%</div></div>
      <div class="card"><div class="text-xs uppercase tracking-wide text-slate-400">Max DD</div><div class="mt-2 font-mono text-2xl text-rose-400">{summary["max_drawdown"]*100:.2f}%</div></div>
      <div class="card"><div class="text-xs uppercase tracking-wide text-slate-400">Liquidations</div><div class="mt-2 font-mono text-2xl {liq_cls}">{summary["n_liq"]}</div></div>
      <div class="card"><div class="text-xs uppercase tracking-wide text-slate-400">Win Months</div><div class="mt-2 font-mono text-2xl text-emerald-400">{summary["green_months"]}/{summary["n_months"]}</div></div>
    </section>
    <section class="grid gap-5 lg:grid-cols-2">
      <div class="card"><h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Equity curve</h2><canvas id="equityChart" height="140"></canvas></div>
      <div class="card"><h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Underwater drawdown</h2><canvas id="ddChart" height="140"></canvas></div>
    </section>
    <section class="card"><h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Monthly returns (%/month)</h2><canvas id="monthChart" height="120"></canvas></section>
    <section class="card overflow-x-auto">
      <h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Month-by-month returns</h2>
      <table><thead><tr><th>Month</th><th>Return</th></tr></thead>
      <tbody>{month_rows or '<tr><td colspan="2">No monthly history yet</td></tr>'}</tbody></table>
    </section>
    <section class="card overflow-x-auto">
      <h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Per-sleeve breakdown</h2>
      <table><thead><tr><th>Sleeve</th><th>Equity</th><th>Realized PnL</th><th>Trades</th><th>Liq</th></tr></thead>
      <tbody>{sleeve_rows or '<tr><td colspan="5">No sleeve history yet</td></tr>'}</tbody></table>
    </section>
    <section class="card overflow-x-auto">
      <h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-300">Open paper positions</h2>
      <table><thead><tr><th>Sleeve</th><th>Symbol</th><th>Dir</th><th>Lev</th><th>Margin</th><th>Notional</th></tr></thead>
      <tbody>{''.join(pos_rows) or '<tr><td colspan="6">No open paper positions</td></tr>'}</tbody></table>
    </section>
  </main>
  <script>
    const DATA = {json.dumps(payload)};
    function draw() {{
      if (!window.Chart) return;
      const grid = {{ color: "rgba(148,163,184,0.12)" }};
      const ticks = {{ color: "#94a3b8" }};
      new Chart(document.getElementById("equityChart"), {{
        type: "line",
        data: {{ labels: DATA.labels, datasets: [{{ data: DATA.equity, borderColor: "#34d399", backgroundColor: "rgba(52,211,153,0.12)", fill: true, tension: 0.25, pointRadius: 0 }}] }},
        options: {{ plugins: {{ legend: {{ display: false }} }}, scales: {{ x: {{ ticks, grid }}, y: {{ ticks, grid }} }} }}
      }});
      new Chart(document.getElementById("ddChart"), {{
        type: "line",
        data: {{ labels: DATA.labels, datasets: [{{ data: DATA.underwater, borderColor: "#fb7185", backgroundColor: "rgba(251,113,133,0.12)", fill: true, tension: 0.25, pointRadius: 0 }}] }},
        options: {{ plugins: {{ legend: {{ display: false }} }}, scales: {{ x: {{ ticks, grid }}, y: {{ ticks, grid }} }} }}
      }});
      new Chart(document.getElementById("monthChart"), {{
        type: "bar",
        data: {{ labels: DATA.months, datasets: [{{ data: DATA.monthRets, backgroundColor: DATA.monthRets.map(v => v >= 0 ? "#34d399" : "#fb7185") }}] }},
        options: {{ plugins: {{ legend: {{ display: false }} }}, scales: {{ x: {{ ticks, grid }}, y: {{ ticks, grid }} }} }}
      }});
    }}
    window.addEventListener("load", () => {{
      draw();
      if (window.lucide) window.lucide.createIcons();
    }});
  </script>
</body>
</html>
"""


def write_html_report(state: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(state), encoding="utf-8")
    return path
