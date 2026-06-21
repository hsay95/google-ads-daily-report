#!/usr/bin/env python3
"""Daily Google Ads PDF Report — CLI entrypoint.

Usage:
  python run.py --dry-run
  python run.py --dry-run --date 2025-01-15
  python run.py                         # sends email
  python run.py --test-account 1234567890 --dry-run   # test-token mode

Exit codes:
  0 = success (possibly with per-account failures noted in the report)
  2 = total failure (auth/discovery completely failed)
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import CFG
from src.logging_util import setup_logging
from src.auth import build_client
from src.discovery import Account, discover_accounts
from src.fetch import fetch_account_safe, AccountData
from src.report import build_pdf
from src.email import build_body, send_email

log = logging.getLogger("run")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Daily Google Ads PDF Report")
    p.add_argument("--dry-run", action="store_true",
                   help="Build PDF + print email body; do NOT send.")
    p.add_argument("--date", dest="date_str", metavar="YYYY-MM-DD",
                   help="Treat this date as 'today' (backfill/testing).")
    p.add_argument("--test-account", metavar="ID",
                   help="Skip MCC discovery; query this single customer ID "
                        "(for test-token access or one-off runs).")
    return p.parse_args()


def resolve_run_date(date_str: str | None) -> date:
    if date_str:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    return date.today()


def _stub_account(cid: str) -> Account:
    return Account(customer_id=cid.replace("-", ""), name=f"Test account {cid}",
                   currency_code="USD", time_zone="UTC")


def main() -> int:
    args = parse_args()
    CFG.ensure_dirs()
    log_file = setup_logging(CFG.logs_dir)
    run_date = resolve_run_date(args.date_str)
    log.info("=== Daily Google Ads Report | run_date=%s dry_run=%s ===",
             run_date, args.dry_run)

    # --- auth ---
    try:
        client = build_client()
    except SystemExit as e:
        return int(e.code or 2)
    except Exception as e:  # noqa: BLE001
        log.exception("Auth failed entirely: %s", e)
        return 2

    # --- discovery ---
    try:
        if args.test_account:
            accounts = [_stub_account(args.test_account)]
            log.info("Test-account mode: %s", args.test_account)
        else:
            accounts = discover_accounts(client, CFG.manager_id, CFG.allowlist)
    except Exception as e:  # noqa: BLE001
        log.exception("Discovery failed entirely: %s", e)
        return 2

    if not accounts:
        log.error("No accounts to report on. Check allowlist / MCC ID / dev-token access.")
        return 2

    # --- fetch per account (one failure never kills the run) ---
    all_data: list[AccountData] = []
    for acc in accounts:
        log.info("Fetching %s (%s)…", acc.name, acc.customer_id)
        all_data.append(fetch_account_safe(client, acc, run_date))

    # --- build PDF ---
    try:
        pdf_path = build_pdf(all_data, run_date, CFG.output_dir)
    except Exception as e:  # noqa: BLE001
        log.exception("PDF build failed: %s", e)
        return 2

    # --- email body preview / send ---
    body = build_body(all_data, run_date)
    print("\n----- EMAIL BODY PREVIEW -----\n")
    print(body)
    print("------------------------------\n")
    log.info("PDF: %s", pdf_path)

    if args.dry_run:
        log.info("--dry-run: NOT sending email. PDF saved at %s", pdf_path)
        return 0

    try:
        send_email(pdf_path, all_data, run_date)
    except Exception as e:  # noqa: BLE001
        log.exception("Email send failed: %s", e)
        log.info("PDF still available at %s", pdf_path)
        return 2

    log.info("=== Done (run_date=%s). Log: %s ===", run_date, log_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
