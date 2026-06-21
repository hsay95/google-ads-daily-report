"""Gmail SMTP send: plain-text body + PDF attachment."""
from __future__ import annotations

import logging
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from config import CFG
from .fetch import AccountData

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent


def build_body(all_data: list[AccountData], run_date: date) -> str:
    from .report import _enrich
    _enrich(all_data)  # idempotent — ensures ad.verdict exists even if PDF wasn't built
    env = Environment(
        loader=FileSystemLoader(str(ROOT / "templates")),
        autoescape=False,  # plain text
        keep_trailing_newline=True,
    )
    env.filters["money"] = _money
    env.filters["num"] = _num
    env.filters["rate"] = _money
    tmpl = env.get_template("email_body.txt.j2")
    return tmpl.render(accounts=all_data, run_date=run_date).strip() + "\n"


def _money(v, cur):
    from .report import fmt_money
    return fmt_money(v, cur)


def _num(v):
    from .report import fmt_num
    return fmt_num(v)


def send_email(pdf_path: Path, all_data: list[AccountData], run_date: date) -> None:
    """Send via Gmail SMTP 587 STARTTLS. Raises on auth/network failure."""
    if not CFG.recipients:
        raise ValueError("No EMAIL_RECIPIENTS configured.")
    if not CFG.gmail_user or not CFG.gmail_app_password:
        raise ValueError("GMAIL_USER / GMAIL_APP_PASSWORD not configured.")

    body = build_body(all_data, run_date)
    subject = f"Daily Google Ads Report · {run_date.strftime('%d %b %Y')}"

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{CFG.email_from_name} <{CFG.gmail_user}>"
    msg["To"] = ", ".join(CFG.recipients)
    msg.set_content(body)

    with open(pdf_path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="pdf",
                           filename=pdf_path.name)

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
        s.starttls()
        s.login(CFG.gmail_user, CFG.gmail_app_password)
        s.send_message(msg)
    log.info("Email sent to %s (%s, %d bytes PDF)",
             ", ".join(CFG.recipients), subject, pdf_path.stat().st_size)
