"""GoogleAdsClient construction."""
from __future__ import annotations

import logging
import sys

from google.ads.googleads.client import GoogleAdsClient

from config import CFG

log = logging.getLogger(__name__)


def build_client() -> GoogleAdsClient:
    """Build the official client from google-ads.yaml + env access level."""
    if not CFG.yaml_path.exists():
        log.error("google-ads.yaml not found at %s", CFG.yaml_path)
        sys.exit(2)

    # Map env access level -> GoogleAdsClient login_default_customer_id etc.
    level = CFG.access_level  # "test" | "standard"
    kwargs = dict(path=str(CFG.yaml_path))
    # The official lib infers production vs test from the dev token's access;
    # we only pass login_customer_account_id for manager accounts.
    if level == "test":
        log.warning("Running in TEST access mode — a single test account must be "
                    "supplied via --test-account.")
    try:
        client = GoogleAdsClient.load_from_storage(str(CFG.yaml_path))
    except Exception as e:  # noqa: BLE001
        log.exception("Failed to build GoogleAdsClient: %s", e)
        sys.exit(2)
    return client
