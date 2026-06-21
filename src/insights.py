"""Derived analytics layered on top of fetched AccountData.

Pure functions only (no I/O) so the logic is testable independently of the
Google Ads API. Produces:

* five-day averages (the baseline for anomaly comparison)
* per-metric deltas (yesterday vs the 5-day average)
* a one-line verdict per account (status + colour-coded parts)
* "wasted spend" search terms (0 conversions AND cost > avg cost/conv)
* a single ranked search-term list (by cost) to replace the 3 redundant tables

Colour rule (per user, 2026-06-20):
  Spend deltas are NEUTRAL (no red/green) — spend is just activity, not good/bad.
  Conversions & Calls deltas ARE coloured — up = green, down = red.

Anomaly rule: |pct| >= ANOMALY_PCT (default 30) vs the 5-day average.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .fetch import AccountData, SearchTerm, WindowTotals


ANOMALY_PCT = 30


# ---------------- data shapes ----------------

@dataclass
class Avg:
    spend: float
    clicks: float
    conv: float
    calls: float


@dataclass
class Delta:
    pct: Optional[float]      # None when no baseline / not computable
    direction: str            # 'up' | 'down' | 'flat' | 'nobl' | 'none'
    flag: bool                # True if |pct| >= ANOMALY_PCT


@dataclass
class Part:
    label: str                # 'Spend' | 'Conv' | 'Calls'
    text: str                 # e.g. '▲18%' / '▼40%' / 'no baseline' / '0'
    flag: bool
    good: Optional[bool]      # None = neutral (spend), True = green, False = red


@dataclass
class Verdict:
    status: str               # 'green' | 'amber' | 'red'
    text: str                 # one-line plain text for email
    parts: list[Part] = field(default_factory=list)
    deltas: dict = field(default_factory=dict)  # 'spend'|'conv'|'calls' -> Delta


# ---------------- core helpers ----------------

def five_day_avg(last5: WindowTotals) -> Avg:
    """Each metric divided by 5 — the baseline for 'is yesterday normal?'."""
    return Avg(
        spend=last5.spend / 5,
        clicks=last5.clicks / 5,
        conv=last5.conversions / 5,
        calls=last5.calls / 5,
    )


def delta(y_value: float | int | None, avg_value: float | int | None) -> Delta:
    """Percentage change of yesterday's value vs the 5-day average.

    Returns direction='nobl' when there is no baseline (avg == 0) but yesterday
    had activity — we can't compute a %, so we don't flag (avoids spurious red).
    """
    if y_value is None:
        return Delta(None, "none", False)
    if not avg_value:  # 0 or None
        if y_value:
            return Delta(None, "nobl", False)
        return Delta(None, "flat", False)
    pct = (y_value - avg_value) / avg_value * 100
    if abs(pct) < 1:
        direction = "flat"
    elif pct > 0:
        direction = "up"
    else:
        direction = "down"
    flag = abs(pct) >= ANOMALY_PCT
    return Delta(round(pct), direction, flag)


def _fmt_delta(d: Delta, zero_label: str | None = None) -> str:
    """Render a delta as a short chip text."""
    if d.direction == "nobl":
        return "no baseline"
    if d.direction == "none":
        return "—"
    if d.pct is None:
        return "—"
    if d.pct == 0 or d.direction == "flat":
        return "≈"
    arrow = "▲" if d.direction == "up" else "▼"
    return f"{arrow}{abs(int(d.pct))}%"


# ---------------- verdict ----------------

def verdict(ad: AccountData) -> Verdict:
    """One-line verdict for an account section / email line.

    Spend: neutral chip (no colour).
    Conv:  coloured (up=green, down=red); '0 conv' special-cased when spend>0.
    Calls: coloured; '0 calls' special-cased when 5-day avg had calls.
    """
    if ad.error or not ad.last5:
        return Verdict("red", "⚠ fetch failed" if ad.error else "no data")

    y = ad.yesterday
    avg = five_day_avg(ad.last5)

    sd = delta(y.spend, avg.spend)
    cd = delta(y.conversions, avg.conv)
    ld = delta(y.calls, avg.calls)

    parts: list[Part] = []

    # Spend — neutral
    parts.append(Part("Spend", _fmt_delta(sd), flag=False, good=None))

    # Conversions — coloured
    if y.spend > 0 and y.conversions == 0:
        conv_text = "0 conv"
        conv_flag = True
        conv_good = False
    else:
        conv_text = _fmt_delta(cd)
        conv_flag = cd.flag
        conv_good = None if cd.direction in ("flat", "nobl", "none") else (cd.direction == "up")
    parts.append(Part("Conv", conv_text, flag=conv_flag, good=conv_good))

    # Calls — coloured
    if y.calls == 0:
        calls_text = "0 calls"
        calls_flag = avg.calls > 0  # only flag if there used to be calls
        calls_good = False if calls_flag else None
    else:
        calls_text = _fmt_delta(ld)
        calls_flag = ld.flag
        calls_good = None if ld.direction in ("flat", "nobl", "none") else (ld.direction == "up")
    parts.append(Part("Calls", calls_text, flag=calls_flag, good=calls_good))

    # Status from conv + calls flags only (spend never sets status)
    flagged = sum(1 for p in (parts[1], parts[2]) if p.flag)
    if (y.spend > 0 and y.conversions == 0) or flagged >= 2:
        status = "red"
    elif flagged == 1:
        status = "amber"
    else:
        status = "green"

    text = " · ".join(f"{p.label} {p.text}" for p in parts)
    return Verdict(status, text, parts, deltas={"spend": sd, "conv": cd, "calls": ld})


# ---------------- search-term views ----------------

def ranked_terms(st_terms: list[SearchTerm], n: int = 10) -> list[SearchTerm]:
    """Single ranked list by cost — replaces the 3 redundant top-5 tables."""
    return sorted(st_terms, key=lambda t: t.cost, reverse=True)[:n]


def wasted_terms(st_terms: list[SearchTerm],
                 avg_cost_per_conv: float | None) -> list[SearchTerm]:
    """Terms with 0 conversions AND cost > avg cost/conv.

    If avg_cost_per_conv is None (no conversions in the baseline window), we
    can't apply the threshold — return an empty list; the caller shows a note.
    """
    if not avg_cost_per_conv:
        return []
    return sorted(
        [t for t in st_terms
         if t.conversions == 0 and t.cost > avg_cost_per_conv],
        key=lambda t: t.cost,
        reverse=True,
    )[:10]


def avg_cost_per_conv(ad: AccountData) -> float | None:
    """Baseline cost/conv from the 5-day window (None if no conversions)."""
    if ad.last5.conversions:
        return ad.last5.spend / ad.last5.conversions
    return None


# ---------------- date formatting ----------------

def fmt_date_dow(date_str: str) -> str:
    """'2026-06-19' -> 'Thu 19 Jun' (readable + shows weekday seasonality)."""
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return dt.strftime("%a %d %b")
    except (ValueError, TypeError):
        return date_str
