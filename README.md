# Daily Google Ads PDF Report

Every morning, pull metrics for **all** Google Ads client accounts under your
MCC, build one PDF (one section per account), and email it to you + your
employee with a short plain-text summary.

No dashboard, no web server, no database. One scheduled script.

---

## What it does

For each enabled, non-manager child account under the MCC:

1. **Summary table** — Today (partial) · Yesterday · Last 5 days:
   Spend · Clicks · Conversions · Cost/Conv · Calls · Cost/Call.
2. **Last 5 days daily breakdown** — one row per day (D-6 … D-2) + a totals row,
   plus a dual-axis trend chart (spend bars + conversions line) embedded as PNG.
3. **Search terms — Yesterday** — three top-5 tables: by clicks / by cost / by conversions.
4. **Search terms — Last 3 days (excl. yesterday)** — same three top-5 tables.

Money is formatted **per account currency** (read from `customer.currency_code`,
never hardcoded). "Today" is labelled partial; conversions lag. Cost/Call is
total window spend ÷ `metrics.phone_calls`.

If one account fails to fetch, its section shows `⚠️ Couldn't fetch data: …`
and the rest of the report still builds and sends.

---

## Setup

### 1. Install Python deps

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

WeasyPrint also needs system libs (pango / cairo / gdk-pixbuf). On Debian/Ubuntu
VPS:

```bash
sudo apt-get install -y libpango-1.0-0 libpangoft2-1.0-0 \
  libcairo2 libgdk-pixbuf2.0-0 shared-mime-info
```

If they are missing, the script automatically falls back to **reportlab**
(pure-Python, no system deps) and notes it in the log + email footer.

### 2. Get Google Ads credentials

You need four things for `google-ads.yaml`:

| Field | Where to get it |
|---|---|
| `developer_token` | Google Ads UI → Tools & Settings → API Center (or [Google Ads API access](https://developers.google.com/google-ads/api/docs/first-call/dev-token)). Apply for **Basic access** for production; **Test access** only works on whitelisted test accounts. |
| `client_id`, `client_secret` | [Google Cloud Console](https://console.cloud.google.com/) → create a project → enable the **Google Ads API** → APIs & Services → Credentials → **Create Credentials → OAuth client ID** → type **Desktop app**. |
| `refresh_token` | Run `python scripts/get_refresh_token.py` (see below). |
| `login_customer_account_id` | Your MCC ID (no dashes), e.g. `1234567890`. |

Get the refresh token (one-time):

```bash
export OAUTH_CLIENT_ID="xxxxx.apps.googleusercontent.com"
export OAUTH_CLIENT_SECRET="GOCSPX-xxxxx"
python scripts/get_refresh_token.py
# Browser opens → sign in with a Google Ads admin account → consent.
# Console prints the refresh_token. Paste it into google-ads.yaml.
```

Then:

```bash
cp google-ads.yaml.example google-ads.yaml
# edit google-ads.yaml with the four values above
cp .env.example .env
# edit .env (Gmail app password, recipients, MCC id, allowlist)
```

### 3. Get a Gmail app password

Used to send mail via `smtp.gmail.com:587` (STARTTLS).

1. The Gmail account you send from must have **2-Step Verification** enabled.
2. Google Account → Security → 2-Step Verification → **App passwords**.
3. Create one named "Ads Report", copy the 16-char code.
4. Put it in `.env` as `GMAIL_APP_PASSWORD` (spaces OK, they're stripped).

### 4. Configure `.env`

```ini
GOOGLE_ADS_MANAGER_ID=1234567890
GOOGLE_ADS_ACCOUNT_ALLOWLIST=             # empty = all accounts; comma-sep IDs to test on one
GOOGLE_ADS_ACCESS_LEVEL=standard          # or "test" if dev token is test-level
GMAIL_USER=you@gmail.com
GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
EMAIL_RECIPIENTS=you@gmail.com,employee@gmail.com
EMAIL_FROM_NAME=Google Ads Daily Report
```

> Tip: set `GOOGLE_ADS_ACCOUNT_ALLOWLIST=1111111111` to test on a single
> account first, then clear it to cover all accounts.

---

## Run it

### Dry run (build PDF, print email body, do NOT send)

```bash
python run.py --dry-run
```

PDF saved to `output/daily_report_YYYYMMDD.pdf`. Email body printed to stdout.

### Backfill / test a specific date

```bash
python run.py --dry-run --date 2025-01-15
```

### Test-token mode (single account, no MCC discovery)

```bash
python run.py --test-account 1111111111 --dry-run
```

### Real run (sends email)

```bash
python run.py
```

---

## Schedule with cron (Hostinger VPS)

**The VPS clock must be in IST** so `date.today()` gives the right "today":

```bash
sudo timedatectl set-timezone Asia/Kolkata
timedatectl                       # confirm "Time zone: Asia/Kolkata (IST, +0530)"
```

Cron line — **07:00 IST daily**:

```cron
30 1 * * * /path/to/google-ads-daily-report/.venv/bin/python /path/to/google-ads-daily-report/run.py >> /path/to/google-ads-daily-report/logs/cron.log 2>&1
```

> 07:00 IST = 01:30 UTC. Cron interprets times in the VPS local timezone, so
> with the VPS set to `Asia/Kolkata` you can also write `0 7 * * *`. Either is
> correct **only if** the timezone is set as above — check before relying on it.

Edit crontab:

```bash
crontab -e
# paste the line above, save
crontab -l                        # verify
```

Logs go to `logs/run-YYYYMMDD_HHMMSS.log` (plus `logs/cron.log` for stderr).

---

## File layout

```
google-ads-daily-report/
├── run.py                 # CLI entrypoint
├── config.py              # .env + google-ads.yaml loader
├── requirements.txt
├── .env.example
├── google-ads.yaml.example
├── .gitignore
├── README.md
├── src/
│   ├── auth.py            # GoogleAdsClient
│   ├── discovery.py       # child account discovery under MCC
│   ├── fetch.py           # GAQL queries, all date windows
│   ├── insights.py        # verdicts, deltas vs 5-day avg, wasted-spend terms
│   ├── report.py          # Jinja2 HTML → WeasyPrint/reportlab PDF + matplotlib chart
│   ├── email.py           # Gmail SMTP send
│   └── logging_util.py
├── templates/
│   ├── report.html.j2
│   ├── stv_ranked.html.j2
│   ├── stv_wasted.html.j2
│   └── email_body.txt.j2
├── scripts/
│   └── get_refresh_token.py
├── logs/                  # git-ignored
├── output/                # git-ignored (PDFs)
└── charts/                # git-ignored (PNGs)
```

---

## Data rules (reference)

- **Cost** comes back in micros → divided by 1,000,000.
- **Money** formatted per `customer.currency_code`; no hardcoded symbol.
- **Today** labelled "Today (partial)" — intraday data is incomplete, conversions lag.
- **Yesterday** may still tick up slightly.
- **Cost/Conv** = spend ÷ conversions; **Cost/Call** = spend ÷ phone_calls.
  Denominator 0 → shown as `—`.
- **Calls** = `metrics.phone_calls` (call assets / call extensions). The footer
  notes Cost/Call uses total spend, not spend isolated to call campaigns.
- **Date windows** (D = run date):
  - Today = D; Yesterday = D−1
  - Last 5 days = D−6 … D−2 (segmented by `segments.date` for the daily table + chart)
  - Search terms yesterday = D−1; Search terms last 3 (excl. yesterday) = D−4 … D−2

---

## Exit codes

- `0` — success (per-account failures are noted in the report and logged).
- `2` — total failure (auth, discovery, PDF build, or email send broke entirely).

One account erroring never kills the run; the report still goes out with a
`⚠️` section for that account.

---

## Security

- `.env`, `google-ads.yaml`, `logs/`, `output/`, `charts/` are all git-ignored.
- **Never** commit credentials, account IDs, or email addresses.
- Email only goes to the `EMAIL_RECIPIENTS` configured in `.env` — nowhere else.
- The Gmail app password is account-scoped and limited to SMTP; it can't read mail.
- See `notes_technical_google_tool.md` for the full security write-up.
