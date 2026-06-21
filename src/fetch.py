"""GAQL queries: account metrics + search-term top-5s across date windows.

Windows (D = run date, account-local via 'date' segments — we pass explicit
YYYY-MM-DD bounds so server-timezone vs account-timezone mismatch is handled
by computing ranges against the account's own clock where possible; for the
MVP we compute ranges in the script's local timezone which the cron aligns
to IST, and segment.date gives us the account's own calendar days back).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from google.ads.googleads.errors import GoogleAdsException

from .discovery import Account
from .discovery import _format_ads_error  # reuse

log = logging.getLogger(__name__)


# ---------------- data shapes ----------------

@dataclass
class DayRow:
    date: str
    spend: float
    clicks: int
    conversions: float
    calls: int

    @property
    def cost_per_conv(self) -> float | None:
        return spend_safe(self.spend, self.conversions)

    @property
    def cost_per_call(self) -> float | None:
        return spend_safe(self.spend, self.calls)


@dataclass
class WindowTotals:
    label: str
    spend: float = 0.0
    clicks: int = 0
    conversions: float = 0.0
    calls: int = 0

    @property
    def cost_per_conv(self) -> float | None:
        return spend_safe(self.spend, self.conversions)

    @property
    def cost_per_call(self) -> float | None:
        return spend_safe(self.spend, self.calls)


@dataclass
class SearchTerm:
    term: str
    clicks: int
    cost: float
    conversions: float


@dataclass
class AccountData:
    account: Account
    today: WindowTotals
    yesterday: WindowTotals
    last5: WindowTotals
    daily: list[DayRow] = field(default_factory=list)
    st_last4: dict[str, list[SearchTerm]] = field(default_factory=dict)
    st_terms: list[SearchTerm] = field(default_factory=list)  # flat list for insights
    error: str | None = None
    # Populated post-fetch by src.insights (kept here so it travels with the data)
    verdict: object | None = None        # insights.Verdict
    _ranked: list = field(default_factory=list)
    _wasted: list = field(default_factory=list)
    _avg_cost_per_conv: float | None = None
    _chart_b64: str = ""


# ---------------- helpers ----------------

MICROS = 1_000_000


def spend_safe(spend: float, denom: float) -> float | None:
    return round(spend / denom, 2) if denom else None


def _fmt(d: date) -> str:
    return d.strftime("%Y-%m-%d")


def windows(run_date: date) -> dict:
    D = run_date
    return {
        "today": (_fmt(D), _fmt(D)),
        "yesterday": (_fmt(D - timedelta(days=1)), _fmt(D - timedelta(days=1))),
        "last5": (_fmt(D - timedelta(days=6)), _fmt(D - timedelta(days=2))),
        # Search terms: last 4 days INCLUDING today (D-3 .. D)
        "st_last4": (_fmt(D - timedelta(days=3)), _fmt(D)),
    }


# ---------------- queries ----------------

_METRIC_QUERY = """
SELECT
  segments.date,
  metrics.cost_micros,
  metrics.clicks,
  metrics.conversions
FROM customer
WHERE segments.date BETWEEN '{start}' AND '{end}'
"""

# metrics.phone_calls is NOT available on the customer resource — only on
# campaign. We query campaigns segmented by date and aggregate client-side.
_CALLS_QUERY = """
SELECT
  segments.date,
  metrics.phone_calls
FROM campaign
WHERE segments.date BETWEEN '{start}' AND '{end}'
"""

# search_term_view does not accept segments.date directly in all API versions;
# we scope via the date range on the report using the 'date' segment through
# the customer resource's WHERE on segments.date is unsupported for STV.
# Instead we use segments.date WHERE clause which IS supported for search_term_view.
_STV_QUERY = """
SELECT
  search_term_view.search_term,
  metrics.clicks,
  metrics.cost_micros,
  metrics.conversions
FROM search_term_view
WHERE segments.date BETWEEN '{start}' AND '{end}'
"""


def _run_query(client, customer_id: str, query: str):
    ga_service = client.get_service("GoogleAdsService")
    return ga_service.search(customer_id=customer_id, query=query)


def _seg_date(seg) -> str:
    """Normalise segments.date to a 'YYYY-MM-DD' string (handles DateString or str)."""
    return seg.date if hasattr(seg, "date") else str(seg)


def _to_day_rows(response, calls_map: dict | None = None) -> list[DayRow]:
    rows: dict[str, DayRow] = {}
    for row in response:
        d = _seg_date(row.segments.date)
        rows[d] = DayRow(
            date=d,
            spend=row.metrics.cost_micros / MICROS,
            clicks=row.metrics.clicks,
            conversions=row.metrics.conversions,
            calls=(calls_map or {}).get(d, 0),
        )
    return rows


def _calls_map(response) -> dict[str, int]:
    """Aggregate campaign-level phone_calls by date."""
    out: dict[str, int] = {}
    for row in response:
        d = _seg_date(row.segments.date)
        out[d] = out.get(d, 0) + row.metrics.phone_calls
    return out


def _totals(label: str, rows: list[DayRow]) -> WindowTotals:
    t = WindowTotals(label)
    for r in rows:
        t.spend += r.spend
        t.clicks += r.clicks
        t.conversions += r.conversions
        t.calls += r.calls
    t.spend = round(t.spend, 2)
    return t


def _search_terms(response) -> list[SearchTerm]:
    terms: dict[str, SearchTerm] = {}
    for row in response:
        term = row.search_term_view.search_term
        if not term:
            continue
        if term in terms:
            terms[term].clicks += row.metrics.clicks
            terms[term].cost += row.metrics.cost_micros / MICROS
            terms[term].conversions += row.metrics.conversions
        else:
            terms[term] = SearchTerm(
                term=term,
                clicks=row.metrics.clicks,
                cost=row.metrics.cost_micros / MICROS,
                conversions=row.metrics.conversions,
            )
    return list(terms.values())


def _top5(terms: list[SearchTerm], key: str) -> list[SearchTerm]:
    return sorted(terms, key=lambda t: getattr(t, key), reverse=True)[:5]


# ---------------- public API ----------------

def fetch_account(client, account: Account, run_date: date) -> AccountData:
    """Fetch all windows for one account. Raises on failure."""
    w = windows(run_date)
    cid = account.customer_id

    # Today
    today_calls = _calls_map(_run_query(client, cid,
        _CALLS_QUERY.format(start=w["today"][0], end=w["today"][1])))
    today_rows = _to_day_rows(_run_query(client, cid,
        _METRIC_QUERY.format(start=w["today"][0], end=w["today"][1])), today_calls)
    today = _totals("Today (partial)", list(today_rows.values()))

    # Yesterday
    y_calls = _calls_map(_run_query(client, cid,
        _CALLS_QUERY.format(start=w["yesterday"][0], end=w["yesterday"][1])))
    y_rows = _to_day_rows(_run_query(client, cid,
        _METRIC_QUERY.format(start=w["yesterday"][0], end=w["yesterday"][1])), y_calls)
    yesterday = _totals("Yesterday", list(y_rows.values()))

    # Last 5 days (segmented for daily table + chart)
    l5_calls = _calls_map(_run_query(client, cid,
        _CALLS_QUERY.format(start=w["last5"][0], end=w["last5"][1])))
    l5_rows = _to_day_rows(_run_query(client, cid,
        _METRIC_QUERY.format(start=w["last5"][0], end=w["last5"][1])), l5_calls)
    daily = sorted(l5_rows.values(), key=lambda r: r.date)
    last5 = _totals("Last 5 days", daily)

    # Search terms — last 4 days including today (D-3 .. D)
    st_terms = _search_terms(_run_query(client, cid,
        _STV_QUERY.format(start=w["st_last4"][0], end=w["st_last4"][1])))

    st = {
        "clicks": _top5(st_terms, "clicks"),
        "cost": _top5(st_terms, "cost"),
        "conversions": _top5(st_terms, "conversions"),
    }

    return AccountData(
        account=account, today=today, yesterday=yesterday,
        last5=last5, daily=daily, st_last4=st, st_terms=st_terms,
    )


def fetch_account_safe(client, account: Account, run_date: date) -> AccountData:
    """Like fetch_account but returns an AccountData with .error set on failure."""
    try:
        return fetch_account(client, account, run_date)
    except GoogleAdsException as e:
        msg = _format_ads_error(e)
        log.warning("Account %s (%s) fetch failed: %s", account.name, account.customer_id, msg)
        return _error_data(account, msg)
    except Exception as e:  # noqa: BLE001
        log.exception("Account %s (%s) unexpected error: %s", account.name, account.customer_id, e)
        return _error_data(account, str(e))


def _error_data(account: Account, msg: str) -> AccountData:
    return AccountData(
        account=account,
        today=WindowTotals("Today (partial)"),
        yesterday=WindowTotals("Yesterday"),
        last5=WindowTotals("Last 5 days"),
        error=msg,
    )
