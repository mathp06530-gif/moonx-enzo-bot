import threading
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from superfusion.cli import main
from superfusion.dashboard import render_html, write_html_report


def _sample_state() -> dict:
    return {
        "mode": "PAPER TRADING",
        "paper_only": True,
        "profile": "SF5_45H75_25Casc_15BC_15VRP",
        "initial_capital": 246.0,
        "equity_history": [
            {"ts": "2026-11-01T00:00:00+00:00", "equity": 246.0, "sleeves": {"H75": 110.7, "Casc": 61.5, "BC": 36.9, "VRP": 36.9}},
            {"ts": "2026-11-15T00:00:00+00:00", "equity": 260.0, "sleeves": {"H75": 118.0, "Casc": 64.0, "BC": 39.0, "VRP": 39.0}},
            {"ts": "2026-12-01T00:00:00+00:00", "equity": 255.0, "sleeves": {"H75": 116.0, "Casc": 63.0, "BC": 38.0, "VRP": 38.0}},
        ],
        "closed_trades": [
            {"engine": "VRP", "net_pnl": 4.0, "exit_reason": "TIME"},
            {"engine": "Casc", "net_pnl": -1.0, "exit_reason": "SL"},
        ],
        "open_positions": [],
        "sleeves": {
            "H75": {"free_cash": 50.0},
            "Casc": {"free_cash": 20.0},
            "BC": {"free_cash": 10.0},
            "VRP": {"free_cash": 10.0},
        },
    }


def test_dashboard_contains_modern_stack_and_offline_tables():
    html = render_html(_sample_state())
    assert "PAPER TRADING ONLY" in html
    assert "cdn.tailwindcss.com" in html
    assert "chart.js" in html
    assert "lucide" in html
    assert "Inter" in html
    assert "JetBrains Mono" in html
    assert "equityChart" in html
    assert "ddChart" in html
    assert "monthChart" in html
    assert "Per-sleeve breakdown" in html
    assert "Month-by-month returns" in html
    assert "Open paper positions" in html
    assert "Monthly CAGR" in html
    assert "Win Months" in html


def test_serve_dashboard_locally(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(
        """
mode: PAPER_TRADING
paper_only: true
profile: SF_60V4_40Casc
capital_eur: 246
data:
  cache_dir: data/cache
  fixture_mode: true
state:
  dir: state
  paper_state: state/paper_state.json
  trades_jsonl: state/trades.jsonl
  trades_csv: state/trades.csv
  equity_csv: state/equity.csv
report:
  html_path: reports/paper_dashboard.html
""",
        encoding="utf-8",
    )
    assert main(["--fixture", "init"]) == 0
    assert main(["--fixture", "step"]) == 0
    html_path = Path("reports/paper_dashboard.html")
    write_html_report(
        __import__("json").loads(Path("state/paper_state.json").read_text(encoding="utf-8")),
        html_path,
    )
    def handler(*args, **kwargs):
        return SimpleHTTPRequestHandler(*args, directory=str(html_path.parent), **kwargs)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/paper_dashboard.html", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        assert resp.status == 200
        assert "PAPER TRADING ONLY" in body
    finally:
        httpd.shutdown()
        httpd.server_close()
