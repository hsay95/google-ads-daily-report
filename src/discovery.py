"""Discover enabled non-manager child accounts under the MCC."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from google.ads.googleads.errors import GoogleAdsException

log = logging.getLogger(__name__)


@dataclass
class Account:
    customer_id: str       # no dashes, 10-digit string
    name: str
    currency_code: str
    time_zone: str


_QUERY = """
SELECT
  customer_client.client_customer,
  customer_client.descriptive_name,
  customer_client.currency_code,
  customer_client.time_zone
FROM customer_client
WHERE customer_client.status = 'ENABLED'
  AND customer_client.manager = FALSE
"""


def _strip(id_str: str) -> str:
    # client_customer comes back as a resource name like "customers/1234567890"
    # or a dashed ID "123-456-7890". Normalise to the bare 10-digit ID.
    return (id_str or "").rsplit("/", 1)[-1].replace("-", "").strip()


def discover_accounts(client, manager_id: str, allowlist: list[str]) -> list[Account]:
    """Return child accounts under the MCC. If allowlist given, filter to it."""
    ga_service = client.get_service("GoogleAdsService")
    accounts: list[Account] = []
    try:
        response = ga_service.search(customer_id=manager_id, query=_QUERY)
        for row in response:
            cc = row.customer_client
            cid = _strip(cc.client_customer)
            if not cid:
                continue
            accounts.append(Account(
                customer_id=cid,
                name=cc.descriptive_name or cid,
                currency_code=cc.currency_code or "USD",
                time_zone=cc.time_zone or "UTC",
            ))
    except GoogleAdsException as e:
        log.error("MCC discovery failed: %s", _format_ads_error(e))
        raise

    # Deduplicate by customer_id
    seen: dict[str, Account] = {}
    for a in accounts:
        seen.setdefault(a.customer_id, a)
    accounts = list(seen.values())

    if allowlist:
        allow = {x.replace("-", "") for x in allowlist}
        kept = [a for a in accounts if a.customer_id in allow]
        log.info("Allowlist active: %d/%d accounts kept", len(kept), len(accounts))
        accounts = kept

    log.info("Discovered %d account(s): %s",
             len(accounts), ", ".join(a.name for a in accounts))
    return accounts


def _format_ads_error(e) -> str:
    parts = []
    for err in e.failure.errors:
        msg = err.message
        if err.error_code and hasattr(err.error_code, "enum") and err.error_code.enum:
            msg = f"{err.error_code.enum.name}: {msg}"
        parts.append(msg)
    return "; ".join(parts) if parts else str(e)
