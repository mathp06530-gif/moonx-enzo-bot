from pathlib import Path

from superfusion.cli import main
from superfusion.dashboard import write_html_report
from superfusion.paper.state import PaperStateStore


def test_cli_init_step_status_report(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(
        """
mode: PAPER_TRADING
paper_only: true
profile: SF_60V4_40Casc
capital_eur: 246
fee_stress: 1
data:
  cache_dir: data/cache
  fixture_mode: true
v4:
  train_if_missing: true
  model_path: models/v4.txt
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
    assert main(["--fixture", "status"]) == 0
    assert main(["--fixture", "report", "--html"]) == 0
    html = Path("reports/paper_dashboard.html").read_text(encoding="utf-8")
    assert "PAPER TRADING" in html
    store = PaperStateStore(
        Path("state/paper_state.json"),
        Path("state/trades.jsonl"),
        Path("state/trades.csv"),
        Path("state/equity.csv"),
    )
    state = store.load()
    write_html_report(state, Path("reports/again.html"))
    # Second step must be idempotent.
    last = state["last_bar_ms"]
    assert main(["--fixture", "step"]) == 0
    assert store.load()["last_bar_ms"] == last
