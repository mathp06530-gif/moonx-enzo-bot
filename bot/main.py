"""Point d'entrée : python -m bot.main --dry-run --once"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from bot.config import Config, ConfigError, load_dotenv
from bot.cycle import run_cycle
from bot.journal import fmt_num
from bot.mcp_client import MoonXClient, MoonXError
from bot.redact import redact
from bot.state_store import load_state, save_state


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ENZO TREND — bot futures MoonX")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Un seul passage puis arrêt (c'est toujours le cas : le cron relance le programme).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Force la simulation : aucun ordre, même si DRY_RUN=false.",
    )
    parser.add_argument(
        "--force-strategy",
        action="store_true",
        help="Analyse la stratégie même si la bougie 4h n'est pas nouvelle.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        cfg = Config.from_env()
    except ConfigError as exc:
        logging.error("%s", exc)
        return 1

    dry_run = True if args.dry_run else cfg.dry_run
    force = bool(args.force_strategy or cfg.force_strategy)
    if dry_run:
        logging.info("SIMULATION (DRY_RUN). Aucun ordre ne sera envoyé. Mode %s, R = %s %%.", cfg.mode, fmt_num(cfg.risk * 100))
    else:
        logging.warning(
            "TRADING RÉEL. Mode %s, R = %s %%. Les ordres partent sur MoonX.",
            cfg.mode,
            fmt_num(cfg.risk * 100),
        )

    url = os.environ.get("MOONX_MCP_URL", "").strip()
    if not url:
        logging.error(
            "MOONX_MCP_URL est absent. Aucun ordre envoyé. "
            "Ajoutez le secret GitHub MOONX_MCP_URL (Settings → Secrets and variables → Actions)."
        )
        return 1
    try:
        state = load_state(cfg.state_path)
    except ConfigError as exc:
        logging.error("%s", exc)
        return 1

    try:
        client = MoonXClient(url, dry_run=dry_run)
    except MoonXError as exc:
        logging.error("%s", redact(str(exc)))
        return 1

    code = 1
    try:
        result = run_cycle(client, state, cfg, dry_run=dry_run, force=force)
        code = result.exit_code
    except Exception as exc:  # dernière barrière : on n'avale pas l'erreur, on ne montre pas le jeton
        logging.error("Erreur inattendue, arrêt sans nouvel ordre : %s", redact(str(exc)))
        code = 1
    finally:
        client.close()
        try:
            save_state(cfg.state_path, state)
        except OSError as exc:
            logging.error("Impossible d'enregistrer l'état : %s", exc)
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
