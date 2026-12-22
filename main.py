#!/usr/bin/env python3
"""CLI for the Acme invoice processing pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bootstrap import ensure_runtime

ensure_runtime()

from config import DEFAULT_AS_OF
from graph import process_invoice, render_langgraph_mermaid
from llm import LLMConfigError, current_provider, require_live_key
from models.models import GraphState
from db import init_inventory, init_payments
from tools.reporting import configure_logging, log_event, render_db_snapshot, render_trace_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Process Acme invoices with a multi-agent pipeline.")
    parser.add_argument("--invoice_path", help="Path to a single invoice file.")
    parser.add_argument("--invoice_dir", help="Directory of invoices to process.")
    parser.add_argument("--as_of", default=DEFAULT_AS_OF.isoformat(), help="Processing as-of date YYYY-MM-DD.")
    parser.add_argument("--gemini", action="store_true", help="Use Gemini instead of Grok.")
    parser.add_argument("--grok", action="store_true", help="Use Grok, the assignment default.")
    parser.add_argument("--trace", action="store_true", help="Print LLM reasoning for each invoice.")
    parser.add_argument("--show-db", action="store_true", help="Print inventory, FX, payments, and run history.")
    parser.add_argument("--show-graph", action="store_true", help="Print the official LangGraph Mermaid diagram.")
    return parser.parse_args()


def iter_invoices(args: argparse.Namespace) -> list[Path]:
    if args.invoice_path:
        return [Path(args.invoice_path)]
    if args.invoice_dir:
        directory = Path(args.invoice_dir)
        return sorted(path for path in directory.iterdir() if path.is_file() and not path.name.startswith("."))
    raise SystemExit("Provide --invoice_path or --invoice_dir.")


def print_reasoning(path: Path, result: GraphState) -> None:
    _ = path
    print()
    print(render_trace_report(result))


def main() -> int:
    args = parse_args()
    logger = configure_logging()
    import config
    import llm

    if args.gemini:
        import os

        os.environ["LLM_MODE"] = "gemini"
        config.LLM_MODE = "gemini"
        llm.LLM_MODE = "gemini"
    elif args.grok:
        import os

        os.environ["LLM_MODE"] = "live"
        config.LLM_MODE = "live"
        llm.LLM_MODE = "live"
    try:
        inspect_only = (args.show_db or args.show_graph) and not args.invoice_path and not args.invoice_dir
        if not inspect_only:
            require_live_key()
    except LLMConfigError as exc:
        log_event(logger, str(exc), stage="config")
        return 2

    init_inventory()
    init_payments()
    if args.show_graph and not args.invoice_path and not args.invoice_dir:
        print(render_langgraph_mermaid())
        if not args.show_db:
            return 0
    if args.show_db and not args.invoice_path and not args.invoice_dir:
        print(render_db_snapshot())
        return 0
    as_of = date.fromisoformat(args.as_of)
    exit_code = 0
    for path in iter_invoices(args):
        log_event(
            logger,
            "Starting invoice run",
            stage="cli",
            invoice_path=str(path),
            llm_mode=llm.LLM_MODE,
            provider=current_provider(),
        )
        try:
            result = process_invoice(str(path), as_of=as_of)
        except Exception as exc:  # noqa: BLE001
            log_event(logger, "Invoice run failed", stage="cli", invoice_path=str(path), error=str(exc))
            exit_code = 1
            continue
        log_event(
            logger,
            "Invoice run complete",
            stage="cli",
            invoice_path=str(path),
            final_status=result.final_status,
            result=None if args.trace else json.loads(result.model_dump_json()),
        )
        if args.trace:
            print_reasoning(path, result)
    if args.show_db:
        print()
        print(render_db_snapshot())
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
