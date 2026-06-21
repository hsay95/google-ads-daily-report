"""Build the PDF: Jinja2 HTML -> WeasyPrint (fallback reportlab) + matplotlib chart."""
from __future__ import annotations

import base64
import io
import logging
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .fetch import AccountData
from . import insights
from .insights import fmt_date_dow

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "templates"


# ---------------- formatting ----------------

def fmt_money(value: float | None, currency: str) -> str:
    if value is None:
        return "—"
    # Use currency symbol when matplotlib/locale supports; keep it simple & safe.
    symbol = {
        "USD": "$", "INR": "₹", "EUR": "€", "GBP": "£", "AUD": "A$",
        "CAD": "C$", "AED": "AED ", "SGD": "S$",
    }.get(currency, f"{currency} ")
    return f"{symbol}{value:,.2f}"


def fmt_num(value: float | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and value != int(value):
        return f"{value:,.2f}"
    return f"{value:,.0f}"


def fmt_rate(value: float | None, currency: str) -> str:
    if value is None:
        return "—"
    return fmt_money(value, currency)


# ---------------- chart ----------------

def render_chart(daily, currency: str, charts_dir: Path,
                 avg_spend: float | None = None) -> str:
    """Spend bars (ax1) + conversions & clicks lines (ax2) + calls markers.

    A dashed horizontal line at the 5-day spend average gives an at-a-glance
    'high/low day' reference. Calls are overlaid as red triangle markers on a
    secondary right axis only when any calls exist (commonly all-zero for
    dental accounts on a given day, in which case we skip them).
    Returns the PNG path.
    """
    daily = daily or []
    dates = [d.date[5:] for d in daily]  # MM-DD
    spend = [d.spend for d in daily]
    conv = [d.conversions for d in daily]
    clicks = [d.clicks for d in daily]
    calls = [d.calls for d in daily]
    has_calls = any(c > 0 for c in calls)

    fig, ax1 = plt.subplots(figsize=(7.2, 2.8))
    ax2 = ax1.twinx()

    bars = ax1.bar(dates, spend, color="#4F86C6", alpha=0.78, label="Spend",
                   width=0.6)
    ax1.set_ylabel(f"Spend ({currency})", color="#4F86C6", fontsize=9)
    ax1.tick_params(axis="y", labelcolor="#4F86C6", labelsize=8)
    ax1.tick_params(axis="x", labelsize=8)

    # Spend value labels on top of bars
    for bar, v in zip(bars, spend):
        ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height(),
                 fmt_money(v, currency), ha="center", va="bottom", fontsize=7)

    # 5-day average reference line (dashed, neutral grey)
    if avg_spend is not None and avg_spend > 0:
        ax1.axhline(avg_spend, color="#888", linestyle="--", linewidth=1,
                    alpha=0.7, zorder=1)
        ax1.text(len(dates) - 0.5, avg_spend, f" avg {fmt_money(avg_spend, currency)}",
                 color="#666", fontsize=7, va="bottom", ha="right")

    # Conversions + clicks as two lines on ax2.
    # Markers only on non-zero days (a dot at y=0 reads as "something happened"
    # when nothing did — line still connects through zero days).
    conv_nonzero = [i for i, v in enumerate(conv) if v > 0]
    clicks_nonzero = [i for i, v in enumerate(clicks) if v > 0]
    ax2.plot(dates, conv, color="#E67E22", marker="o", linewidth=2,
             label="Conversions", markersize=5, markevery=conv_nonzero)
    ax2.plot(dates, clicks, color="#27AE60", marker="s", linewidth=1.5,
             linestyle=":", label="Clicks", markersize=4, alpha=0.85,
             markevery=clicks_nonzero)
    ax2.set_ylabel("Conversions / Clicks", fontsize=9)
    ax2.tick_params(axis="y", labelsize=8)

    # Calls as red triangle markers on a third (scaled) axis — only if present,
    # and only on days that actually had calls (never plot a 0-call marker).
    if has_calls:
        ax3 = ax1.twinx()
        ax3.spines["right"].set_position(("axes", 1.08))
        calls_nonzero = [i for i, v in enumerate(calls) if v > 0]
        ax3.plot(dates, calls, color="#C0392B", marker="^", linewidth=0,
                 label="Calls", markersize=8, markevery=calls_nonzero)
        ax3.set_ylabel("Calls", color="#C0392B", fontsize=8)
        ax3.tick_params(axis="y", labelcolor="#C0392B", labelsize=7)
        ax3.margins(y=0.3)

    ax1.set_title("Daily Spend (bars) · Conversions / Clicks (lines) "
                  f"{'· Calls (▲)' if has_calls else ''} · Last 5 days",
                  fontsize=9.5)
    ax1.grid(axis="y", linestyle="--", alpha=0.3)

    # Combined legend (top-right, compact)
    handles = [bars]
    labels = ["Spend"]
    h2, l2 = ax2.get_legend_handles_labels()
    handles += h2
    labels += l2
    if has_calls:
        h3, l3 = ax3.get_legend_handles_labels()
        handles += h3
        labels += l3
    ax1.legend(handles, labels, fontsize=7, loc="upper left",
               framealpha=0.9, ncol=2)

    fig.tight_layout()

    charts_dir.mkdir(parents=True, exist_ok=True)
    out = charts_dir / f"chart_{'-'.join(dates) or 'empty'}.png"
    fig.savefig(out, dpi=130, bbox_inches="tight")
    plt.close(fig)
    return str(out)


def _img_b64(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


# ---------------- insights enrichment ----------------

def _enrich(all_data: list[AccountData]) -> None:
    """Compute verdict + ranked/wasted search terms + avg cost/conv per account.

    Mutates each AccountData in place. Safe to call before either render path
    (WeasyPrint or reportlab). Idempotent.
    """
    for ad in all_data:
        if ad.error:
            ad.verdict = insights.verdict(ad)  # returns 'red' fetch-failed verdict
            ad._ranked = []
            ad._wasted = []
            ad._avg_cost_per_conv = None
            continue
        ad.verdict = insights.verdict(ad)
        ad._avg_cost_per_conv = insights.avg_cost_per_conv(ad)
        ad._ranked = insights.ranked_terms(ad.st_terms)
        ad._wasted = insights.wasted_terms(ad.st_terms, ad._avg_cost_per_conv)


# ---------------- HTML render ----------------

def _build_html(all_data: list[AccountData], run_date: date, fallback_note: str | None) -> str:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html"]),
    )
    env.filters["money"] = fmt_money
    env.filters["num"] = fmt_num
    env.filters["rate"] = fmt_rate
    env.filters["dow"] = fmt_date_dow
    tmpl = env.get_template("report.html.j2")

    # Pre-render charts as base64 so a single self-contained HTML works.
    for ad in all_data:
        if ad.error or not ad.daily:
            ad._chart_b64 = ""
        else:
            try:
                avg_spend = insights.five_day_avg(ad.last5).spend
                p = render_chart(ad.daily, ad.account.currency_code,
                                 ROOT / "charts", avg_spend=avg_spend)
                ad._chart_b64 = _img_b64(p)
            except Exception as e:  # noqa: BLE001
                log.warning("Chart failed for %s: %s", ad.account.name, e)
                ad._chart_b64 = ""

    return tmpl.render(
        accounts=all_data,
        run_date=run_date,
        today_label="Today (partial)",
        fallback_note=fallback_note,
    )


# ---------------- PDF render ----------------

def build_pdf(all_data: list[AccountData], run_date: date, output_dir: Path) -> Path:
    """Render HTML -> PDF. WeasyPrint primary; reportlab fallback."""
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = output_dir / f"daily_report_{run_date.strftime('%Y%m%d')}.pdf"
    fallback_note = None

    _enrich(all_data)

    try:
        from weasyprint import HTML
        html = _build_html(all_data, run_date, fallback_note)
        HTML(string=html).write_pdf(str(pdf_path))
        log.info("PDF written via WeasyPrint: %s", pdf_path)
        return pdf_path
    except Exception as e:  # noqa: BLE001
        log.warning("WeasyPrint unavailable/failed (%s); falling back to reportlab.", e)
        fallback_note = ("PDF rendered with reportlab (WeasyPrint unavailable on this host).")
        try:
            return _build_pdf_reportlab(all_data, run_date, pdf_path, fallback_note)
        except Exception as e2:  # noqa: BLE001
            log.exception("reportlab fallback failed: %s", e2)
            raise


# ---------------- reportlab fallback ----------------

def _build_pdf_reportlab(all_data: list[AccountData], run_date: date,
                         pdf_path: Path, fallback_note: str | None) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table,
                                    TableStyle, PageBreak, Image as RLImage)
    from reportlab.lib.enums import TA_CENTER, TA_LEFT

    doc = SimpleDocTemplate(str(pdf_path), pagesize=A4,
                            leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], spaceBefore=6, spaceAfter=4)
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=7, textColor=colors.grey)
    center = ParagraphStyle("center", parent=styles["Title"], alignment=TA_CENTER, fontSize=16)
    verdict_green = ParagraphStyle("vg", parent=styles["Normal"], fontSize=9,
                                   textColor=colors.white, backColor=colors.HexColor("#2E7D32"),
                                   leftIndent=4, rightIndent=4, spaceBefore=2, spaceAfter=4,
                                   borderPadding=4)
    verdict_amber = ParagraphStyle("va", parent=verdict_green,
                                   backColor=colors.HexColor("#B8860B"))
    verdict_red = ParagraphStyle("vr", parent=verdict_green,
                                 backColor=colors.HexColor("#C0392B"))

    def _rl_table(rows, highlight_row=None, grey_row=None, totals_row=None):
        t = Table(rows, hAlign="LEFT")
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4F86C6")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        if highlight_row is not None:
            style.append(("BACKGROUND", (0, highlight_row), (-1, highlight_row),
                          colors.HexColor("#fff3cd")))
            style.append(("FONTNAME", (0, highlight_row), (-1, highlight_row), "Helvetica-Bold"))
        if grey_row is not None:
            style.append(("BACKGROUND", (0, grey_row), (-1, grey_row),
                          colors.HexColor("#eeeeee")))
            style.append(("TEXTCOLOR", (0, grey_row), (-1, grey_row), colors.grey))
            style.append(("FONTNAME", (0, grey_row), (-1, grey_row), "Helvetica-Oblique"))
        if totals_row is not None:
            style.append(("BACKGROUND", (0, totals_row), (-1, totals_row),
                          colors.HexColor("#e8eef7")))
            style.append(("FONTNAME", (0, totals_row), (-1, totals_row), "Helvetica-Bold"))
        t.setStyle(TableStyle(style))
        return t

    def _stv_ranked(terms, cur):
        rows = [["Search term", "Clicks", "Cost", "Conversions", "Cost/Conv"]]
        zero_rows = []
        for i, s in enumerate(terms, start=1):
            cpc = fmt_rate(s.cost / s.conversions if s.conversions else None, cur)
            rows.append([s.term, fmt_num(s.clicks), fmt_money(s.cost, cur),
                         fmt_num(s.conversions), cpc])
            if s.conversions == 0:
                zero_rows.append(i)
        if not terms:
            rows.append(["No data", "", "", "", ""])
        t = Table(rows, hAlign="LEFT")
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E67E22")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        for r in zero_rows:
            style.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#fdecea")))
        t.setStyle(TableStyle(style))
        return t

    def _stv_wasted(terms, cur, avg_cpc):
        rows = [["Search term", "Clicks", "Cost", "Cost/Conv (baseline)"]]
        for s in terms:
            rows.append([s.term, fmt_num(s.clicks), fmt_money(s.cost, cur),
                         fmt_rate(avg_cpc, cur)])
        t = Table(rows, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#C0392B")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fdecea")]),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        return t

    elems = []
    elems.append(Paragraph("Daily Google Ads Report", center))
    elems.append(Paragraph(run_date.strftime("%d %b %Y"), small))
    elems.append(Spacer(1, 6 * mm))

    for ad in all_data:
        acc = ad.account
        elems.append(Paragraph(f"{acc.name} · {acc.currency_code} · {run_date.strftime('%d %b %Y')}", h2))

        # Verdict banner
        if ad.verdict:
            vstyle = {"green": verdict_green, "amber": verdict_amber,
                      "red": verdict_red}.get(ad.verdict.status, verdict_green)
            elems.append(Paragraph(ad.verdict.text, vstyle))

        if ad.error:
            elems.append(Paragraph(f"⚠️ Couldn't fetch data: {ad.error}", styles["Normal"]))
            elems.append(PageBreak())
            continue

        cur = acc.currency_code
        # Summary table — Yesterday row tinted, Today row greyed
        sum_rows = [["Window", "Spend", "Clicks", "Conversions", "Cost/Conv", "Calls", "Cost/Call"]]
        for w in (ad.today, ad.yesterday, ad.last5):
            sum_rows.append([w.label, fmt_money(w.spend, cur), fmt_num(w.clicks),
                             fmt_num(w.conversions), fmt_rate(w.cost_per_conv, cur),
                             fmt_num(w.calls), fmt_rate(w.cost_per_call, cur)])
        elems.append(_rl_table(sum_rows, highlight_row=2, grey_row=1))
        elems.append(Spacer(1, 4 * mm))

        # Daily table — dow dates, totals row
        daily_rows = [["Date", "Spend", "Clicks", "Conversions", "Cost/Conv", "Calls", "Cost/Call"]]
        for d in ad.daily:
            daily_rows.append([fmt_date_dow(d.date), fmt_money(d.spend, cur), fmt_num(d.clicks),
                               fmt_num(d.conversions), fmt_rate(d.cost_per_conv, cur),
                               fmt_num(d.calls), fmt_rate(d.cost_per_call, cur)])
        daily_rows.append(["TOTALS", fmt_money(ad.last5.spend, cur), fmt_num(ad.last5.clicks),
                           fmt_num(ad.last5.conversions), fmt_rate(ad.last5.cost_per_conv, cur),
                           fmt_num(ad.last5.calls), fmt_rate(ad.last5.cost_per_call, cur)])
        elems.append(_rl_table(daily_rows, totals_row=len(daily_rows) - 1))
        elems.append(Spacer(1, 3 * mm))

        # Chart
        if ad.daily:
            try:
                avg_spend = insights.five_day_avg(ad.last5).spend
                p = render_chart(ad.daily, cur, ROOT / "charts", avg_spend=avg_spend)
                elems.append(RLImage(p, width=160 * mm, height=62 * mm))
            except Exception as e:  # noqa: BLE001
                log.warning("reportlab chart embed failed: %s", e)
        elems.append(Spacer(1, 4 * mm))

        # Search terms — ranked + wasted
        elems.append(Paragraph("Search terms — Last 4 days (incl. today)", h2))
        elems.append(_stv_ranked(ad._ranked, cur))
        elems.append(Spacer(1, 3 * mm))
        if ad._avg_cost_per_conv is None:
            elems.append(Paragraph(
                "Wasted spend: no baseline cost/conv (0 conversions in last 5 days).", small))
        elif not ad._wasted:
            elems.append(Paragraph("Wasted spend: none ✓", small))
        else:
            elems.append(_stv_wasted(ad._wasted, cur, ad._avg_cost_per_conv))
        elems.append(PageBreak())

    # Footer note
    note = ("Today = partial intraday data; conversions lag. "
            "Cost/Call = total window spend ÷ phone_calls (not spend isolated to call campaigns). "
            "Verdict flag = yesterday's conv/calls deviating ≥30% from the 5-day average. "
            "Wasted spend = search terms with 0 conversions AND cost > avg cost/conv. "
            f"{'/' + fallback_note if fallback_note else ''}")
    elems.append(Paragraph(note, small))

    doc.build(elems)
    log.info("PDF written via reportlab: %s", pdf_path)
    return pdf_path
