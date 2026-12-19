"""PAPER TRADING CLI for Super-Fusion."""

from __future__ import annotations

import argparse
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rich.console import Console
from rich.table import Table

from superfusion.config import load_config
from superfusion.constants import PAPER_ONLY, PAPER_TRADING_LABEL
from superfusion.dashboard import write_html_report
from superfusion.data.market import load_market_data
from superfusion.paper.metrics import summarize_paper_state
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.paper.state import PaperStateStore
from superfusion.profiles import PROFILES
from superfusion.safety import assert_paper_only, scan_source_for_live_markers

console = Console()


def _banner() -> None:
    console.print(f"[bold cyan]{PAPER_TRADING_LABEL}[/]  Super-Fusion  |  PAPER_ONLY={PAPER_ONLY}")


def _store(cfg) -> PaperStateStore:
    return PaperStateStore(cfg.paper_state, cfg.trades_jsonl, cfg.trades_csv, cfg.equity_csv)


def _symbols(cfg):
    return cfg.symbols


def cmd_init(cfg, catch_up: bool = False) -> int:
    assert_paper_only()
    _banner()
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    cfg.cache_dir.mkdir(parents=True, exist_ok=True)
    mkt = load_market_data(
        cfg.cache_dir,
        symbols=_symbols(cfg) or None,
        fixture_mode=cfg.fixture_mode,
        refresh=not cfg.fixture_mode,
        timeout_s=cfg.request_timeout_s,
        max_retries=cfg.max_retries,
    )
    port = build_portfolio_from_config(mkt, cfg)
    if catch_up:
        port.step_new_bars(catch_up=True)
    store = _store(cfg)
    store.save(port.to_state())
    console.print(f"Initialized {PAPER_TRADING_LABEL} state at {cfg.paper_state}")
    console.print(f"Profile {cfg.profile} | capital {cfg.capital_eur:.2f} EUR | bars {mkt.n_t}")
    return 0


def cmd_step(cfg) -> int:
    assert_paper_only()
    _banner()
    store = _store(cfg)
    if not store.exists():
        console.print("State missing; running init first.")
        cmd_init(cfg, catch_up=False)
    mkt = load_market_data(
        cfg.cache_dir,
        symbols=_symbols(cfg),
        fixture_mode=cfg.fixture_mode,
        refresh=not cfg.fixture_mode,
        timeout_s=cfg.request_timeout_s,
        max_retries=cfg.max_retries,
    )
    port = build_portfolio_from_config(mkt, cfg)
    state = store.load()
    port.load_state(state)
    before = port.last_bar_ms
    stepped = port.step_new_bars(catch_up=True)
    new_state = port.to_state()
    store.save(new_state)
    new_trades = new_state["closed_trades"][len(state.get("closed_trades") or []) :]
    store.append_trades(new_trades)
    if stepped:
        last = new_state["equity_history"][-1]
        store.append_equity(last["ts"], float(last["equity"]), cfg.profile)
    if not stepped:
        console.print(f"No new closed 4H bar. Last processed: {before}")
    else:
        console.print(f"Processed {len(stepped)} new 4H bar(s). Equity {stepped[-1]['equity']:.4f} EUR")
    return 0


def cmd_status(cfg) -> int:
    assert_paper_only()
    _banner()
    store = _store(cfg)
    state = store.load()
    summary = summarize_paper_state(state)
    table = Table(title=f"{PAPER_TRADING_LABEL} status")
    table.add_column("Metric")
    table.add_column("Value")
    table.add_row("Profile", str(summary["profile"]))
    table.add_row("Equity EUR", f"{summary['equity']:.4f}")
    table.add_row("Realized PnL", f"{summary['realized_pnl']:.4f}")
    table.add_row("Max DD", f"{summary['max_drawdown']*100:.2f}%")
    table.add_row("Liquidations", str(summary["n_liq"]))
    table.add_row("Closed trades", str(summary["n_trades"]))
    table.add_row("Green months", f"{summary['green_months']}/{summary['n_months']}")
    console.print(table)
    pos = Table(title="Open paper positions")
    pos.add_column("Sleeve")
    pos.add_column("Symbol")
    pos.add_column("Dir")
    pos.add_column("Lev")
    pos.add_column("Margin")
    for p in summary["open_positions"]:
        pos.add_row(
            str(p.get("sleeve", "")),
            str(p.get("sym", "")),
            str(p.get("dir", "")),
            f"{float(p.get('lev', 0.0)):.2f}",
            f"{float(p.get('margin', 0.0)):.2f}",
        )
    console.print(pos)
    if summary["monthly_returns"]:
        mt = Table(title="Monthly returns")
        mt.add_column("Month")
        mt.add_column("Return")
        for month, ret in summary["monthly_returns"]:
            mt.add_row(month, f"{ret:+.2f}%")
        console.print(mt)
    return 0


def cmd_report(cfg, html: bool) -> int:
    assert_paper_only()
    _banner()
    state = _store(cfg).load()
    summary = summarize_paper_state(state)
    console.print_json(json.dumps({k: v for k, v in summary.items() if k != "open_positions"}, default=str))
    if html:
        path = write_html_report(state, cfg.html_path)
        console.print(f"Wrote {PAPER_TRADING_LABEL} dashboard: {path}")
    return 0


def cmd_serve(cfg, port: int = 8080) -> int:
    assert_paper_only()
    _banner()
    store = _store(cfg)
    if not store.exists():
        console.print("State missing; run init/step first.")
        return 1
    path = write_html_report(store.load(), cfg.html_path)
    directory = str(path.parent.resolve())
    handler = partial(SimpleHTTPRequestHandler, directory=directory)
    host = "127.0.0.1"
    httpd = ThreadingHTTPServer((host, int(port)), handler)
    url = f"http://{host}:{int(port)}/{path.name}"
    console.print(f"{PAPER_TRADING_LABEL} dashboard: {url}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        console.print("Stopped PAPER TRADING dashboard server.")
    finally:
        httpd.server_close()
    return 0


def cmd_backtest_check(cfg) -> int:
    assert_paper_only()
    _banner()
    hits = scan_source_for_live_markers(Path("src"))
    if hits:
        console.print(f"[red]Live markers found:[/] {hits}")
        return 1
    cfg.fixture_mode = True
    mkt = load_market_data(cfg.cache_dir, fixture_mode=True, refresh=False)
    port = build_portfolio_from_config(mkt, cfg)
    port.step_new_bars(catch_up=True)
    state = port.to_state()
    summary = summarize_paper_state(state)
    console.print(
        f"Fixture backtest-check: equity={summary['equity']:.4f} "
        f"trades={summary['n_trades']} liq={summary['n_liq']} mode={PAPER_TRADING_LABEL}"
    )
    if summary["n_liq"] != 0:
        console.print("[yellow]Fixture path produced liquidations; review risk settings.[/]")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=f"{PAPER_TRADING_LABEL} Super-Fusion bot")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--profile", choices=sorted(PROFILES), default=None)
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--fee-stress", type=int, choices=[1, 2], default=None)
    p.add_argument("--fixture", action="store_true", help="Use offline fixture market data")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="Create PAPER TRADING state")
    sub.add_parser("step", help="Idempotent 4H paper step")
    sub.add_parser("status", help="Read-only PAPER TRADING status")
    rep = sub.add_parser("report", help="Print PAPER TRADING report")
    rep.add_argument("--html", action="store_true")
    sub.add_parser("backtest-check", help="Offline fixture verification")
    serve = sub.add_parser("serve", help="Serve the PAPER TRADING HTML dashboard")
    serve.add_argument("--port", type=int, default=8080)
    return p


def main(argv: list[str] | None = None) -> int:
    assert_paper_only()
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    if args.profile:
        cfg.profile = args.profile
    if args.capital is not None:
        cfg.capital_eur = args.capital
    if args.fee_stress is not None:
        cfg.fee_stress = args.fee_stress
    if args.fixture:
        cfg.fixture_mode = True
    cfg.validate()
    if args.cmd == "init":
        return cmd_init(cfg)
    if args.cmd == "step":
        return cmd_step(cfg)
    if args.cmd == "status":
        return cmd_status(cfg)
    if args.cmd == "report":
        return cmd_report(cfg, html=args.html)
    if args.cmd == "backtest-check":
        return cmd_backtest_check(cfg)
    if args.cmd == "serve":
        return cmd_serve(cfg, port=args.port)
    raise ValueError(args.cmd)
