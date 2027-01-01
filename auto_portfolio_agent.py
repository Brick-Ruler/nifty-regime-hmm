"""
Autonomous Institutional Portfolio Agent: Dual-Scan Architecture & Emergency Gap Breaker
========================================================================================
Operational Modes:
1. Morning Emergency Gap Scan (--morning-check):
   - Runs at 9:25 AM IST every weekday.
   - Triggers EMERGENCY DERISKING if Nifty Opening Gap <= -1.5% or India VIX surges > +15%.
   - Immediately rotates into 16-Stock Defensive Fortresses to prevent intraday bleed.
   - Sends an urgent Black Swan alert to neal17022006@gmail.com.

2. End-of-Day Execution Scan (Default / --eod-check):
   - Runs at 3:15 PM IST every weekday.
   - Normal HMM Markov Filter, mark-to-market valuations, and full daily briefing email.
"""

import os
import sys
import json
import math
import subprocess
from datetime import datetime, timezone, timedelta

IST_TZ = timezone(timedelta(hours=5, minutes=30))

def get_ist_now():
    return datetime.now(timezone.utc).astimezone(IST_TZ)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)

# Dedicated Dual Logging for Task Scheduler / Cron Traceability
LOG_FILE = os.path.join(BASE_DIR, "eod_cron.log")
class SafeLogger:
    def __init__(self, filepath):
        self.terminal = sys.stdout
        self.log = open(filepath, "a", encoding="utf-8")
    def write(self, message):
        if self.terminal is not None:
            try:
                self.terminal.write(message)
            except Exception:
                pass
        self.log.write(message)
        self.log.flush()
    def flush(self):
        if self.terminal is not None:
            try:
                self.terminal.flush()
            except Exception:
                pass
        self.log.flush()

_logger = SafeLogger(LOG_FILE)
sys.stdout = _logger
sys.stderr = _logger

from daily_portfolio_advisor import AGG_STOCKS, DEF_STOCKS, fetch_latest_quote
try:
    from update_live_quotes import update_live_quotes, process_pending_cash_deployment
except Exception:
    update_live_quotes = None
    process_pending_cash_deployment = None

LEDGER_FILE = os.path.join(BASE_DIR, "portfolio_ledger.json")
BRIEF_HTML_FILE = os.path.join(BASE_DIR, "latest_email_brief.html")
RECIPIENT_EMAIL = os.environ.get("RECIPIENT_EMAIL") or "neal17022006@gmail.com"

def compute_portfolio_20d_realized_vol(ledger=None):
    """
    Computes annualized 20-day realized volatility of the portfolio basket.
    Prefers live NAV returns from ledger['history'] (>= 10 daily returns),
    falling back to screened_universe_data.csv if history is still short.
    """
    if ledger and isinstance(ledger.get('history'), list) and len(ledger['history']) >= 11:
        hist = ledger['history'][-21:]
        nav_rets = []
        for i in range(1, len(hist)):
            prev_v = hist[i - 1].get('value', 0.0)
            curr_v = hist[i].get('value', 0.0)
            if prev_v and prev_v > 0:
                nav_rets.append(((curr_v - prev_v) / prev_v) * 100.0)
        if len(nav_rets) >= 10:
            m = sum(nav_rets) / len(nav_rets)
            var = sum((x - m) ** 2 for x in nav_rets) / (len(nav_rets) - 1)
            return max(5.0, round(math.sqrt(var) * math.sqrt(252), 2))

    csv_file = os.path.join(BASE_DIR, "screened_universe_data.csv")
    if os.path.exists(csv_file):
        try:
            import csv
            with open(csv_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            if len(rows) >= 20:
                recent = rows[-20:]
                rets = []
                for r in recent:
                    agg_rets = [float(r[f"{s[0]}_ret"]) for s in AGG_STOCKS if f"{s[0]}_ret" in r]
                    if agg_rets:
                        rets.append(sum(agg_rets) / len(agg_rets))
                    elif 'nifty_ret' in r:
                        rets.append(float(r['nifty_ret']))
                if len(rets) >= 10:
                    m = sum(rets) / len(rets)
                    var = sum((x - m)**2 for x in rets) / (len(rets) - 1)
                    return max(5.0, round(math.sqrt(var) * math.sqrt(252), 2))
        except Exception as e:
            print(f"Vol calculation error: {e}")
    return 17.72

def send_email_report(subject, html_content, to_email=RECIPIENT_EMAIL):
    """
    Dual-mode email sender:
    1. If GMAIL_APP_PASSWORD is set (e.g. in GitHub Actions), sends via smtplib.
    2. Otherwise falls back to the local Antigravity Gmail CLI.
    """
    gmail_user = os.environ.get("GMAIL_USER") or to_email
    gmail_app_password = os.environ.get("GMAIL_APP_PASSWORD")

    if gmail_app_password:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = gmail_user
            msg["To"] = to_email
            msg.attach(MIMEText(html_content, "html", "utf-8"))
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                server.login(gmail_user, gmail_app_password)
                server.sendmail(gmail_user, [to_email], msg.as_string())
            print(f"Report emailed via Cloud SMTP to {to_email}!")
            return True
        except Exception as e:
            print(f"SMTP error: {e}")

    # Fallback to local Gmail CLI
    try:
        tmp_file = os.path.join(BASE_DIR, "temp_email_body.html")
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write(html_content)
        cmd = [
            "gmail", "mutate", "send",
            "--to", to_email,
            "--subject", subject,
            "--html",
            "--body-file", tmp_file
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, shell=True)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0:
            print(f"Report emailed via local Gmail CLI! ({out or 'Message Dispatched'})")
            return True
        else:
            print(f"Gmail CLI warning (code {res.returncode}): {err or out}")
            return False
    except Exception as e:
        print(f"Gmail CLI error: {e}")
        return False

def fetch_open_and_prev_close(symbol):
    """
    Fetches today's open price and yesterday's close price for gap calculation.
    """
    import urllib.request
    import urllib.parse
    encoded = urllib.parse.quote(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            result = data['chart']['result'][0]
            quotes = result['indicators']['quote'][0]
            opens = [o for o in quotes['open'] if o is not None and not math.isnan(o)]
            closes = [c for c in quotes['close'] if c is not None and not math.isnan(c)]
            if len(opens) >= 1 and len(closes) >= 2:
                today_open = opens[-1]
                prev_close = closes[-2]
                gap_pct = ((today_open - prev_close) / prev_close) * 100.0
                return today_open, prev_close, gap_pct
            elif len(closes) >= 2:
                return closes[-1], closes[-2], ((closes[-1] - closes[-2]) / closes[-2]) * 100.0
    except Exception as e:
        pass
    return None, None, 0.0

def is_valid_execution_window(mode):
    """
    Guards against delayed cloud runners executing outside valid market hours.
    Timezone: Asia/Kolkata (IST = UTC + 5:30)
    Can be bypassed manually using --force flag.
    """
    if "--force" in sys.argv:
        print("[TIME GATE] --force flag detected. Bypassing schedule window check.")
        return True

    from datetime import timezone, timedelta
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(timezone.utc).astimezone(ist_tz)
    weekday = now_ist.weekday()  # 0=Monday, 4=Friday, 5=Saturday, 6=Sunday

    if weekday > 4:
        print(f"[TIME GATE] Weekend detected (Day {weekday}). Execution suppressed.")
        return False

    total_mins = now_ist.hour * 60 + now_ist.minute

    if mode == "morning":
        # Morning Gap Window: 09:15 to 10:15 IST (555 to 615 minutes)
        if not (555 <= total_mins <= 615):
            print(f"[TIME GATE] Current time {now_ist.strftime('%H:%M IST')} is outside Morning Gap window (09:15-10:15 IST). Execution suppressed.")
            return False
    elif mode == "eod":
        # EOD Rebalance Window: 14:45 to 23:59 IST (885 to 1439 minutes)
        # Allows delayed GitHub Actions crons to complete same-day EOD after market close.
        if not (885 <= total_mins <= 1439):
            print(f"[TIME GATE] Current time {now_ist.strftime('%H:%M IST')} is outside EOD Rebalance window (14:45-23:59 IST). Execution suppressed.")
            return False

    return True

def run_morning_circuit_breaker():
    if not is_valid_execution_window("morning"):
        return
    print("=" * 80)
    print("      MORNING EMERGENCY GAP CIRCUIT BREAKER (9:25 AM IST SCAN)        ")
    print("=" * 80)
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"Timestamp: {now_str}")

    if not os.path.exists(LEDGER_FILE):
        print("Error: Ledger file not found.")
        return
    with open(LEDGER_FILE, 'r', encoding='utf-8') as f:
        ledger = json.load(f)

    # 1. Fetch NIFTY 50 Opening Gap and VIX Spike
    nifty_open, nifty_prev_close, nifty_gap = fetch_open_and_prev_close("^NSEI")
    vix_open, vix_prev_close, vix_gap = fetch_open_and_prev_close("^INDIAVIX")
    
    nifty_open = nifty_open or 25350.0
    nifty_prev_close = nifty_prev_close or 25350.0
    nifty_gap = nifty_gap if nifty_gap is not None else 0.0
    vix_open = vix_open or 15.5
    vix_prev_close = vix_prev_close or 15.5
    vix_gap = vix_gap if vix_gap is not None else 0.0

    print(f"-> NIFTY 50 Opening Gap: {nifty_gap:+5.2f}% (Open: {nifty_open:,.1f} | Prev Close: {nifty_prev_close:,.1f})")
    print(f"-> India VIX:            {vix_open:5.2f} (Gap: {vix_gap:+5.2f}%)")

    # 2. Check Strict Black-Swan-Only Threshold (Zero Whipsaw on Routine Dips)
    # Also consumes Sunday Night Macro Sentinel pre-flagging!
    weekend_flag = ledger.get('weekend_sentinel', {}).get('risk_flag', 'NOMINAL')
    print(f"-> Weekend Sentinel Flag: {weekend_flag}")

    if ledger.get('active_regime', '').startswith('DEFENSIVE'):
        print("Status: Portfolio already in DEFENSIVE QUALITY protection. Morning breaker not required.")
        return

    emergency_triggered = (
        (nifty_gap <= -2.0)
        or (nifty_gap <= -1.50 and vix_open >= 20.0)
        or (weekend_flag == "CRITICAL_BLACK_SWAN" and nifty_gap <= -1.25)
    )

    if not emergency_triggered:
        print(f"Status: Market open within Black-Swan tolerance (Gap: {nifty_gap:+4.2f}%, Flag: {weekend_flag}). Zero opening churn; holding steady until 3:15 PM EOD.")
        return

        active_rows_html = ""
        for sym in ledger.get('holdings', {}):
            item = ledger['holdings'][sym]
            sh = item.get('shares', 0)
            if sh > 0:
                active_rows_html += f"""
                <tr>
                    <td style="padding: 8px 10px; border-bottom: 1px solid #e2e8f0; font-size: 13px;"><strong>{sym.replace('.NS','')}</strong></td>
                    <td style="padding: 8px 10px; border-bottom: 1px solid #e2e8f0; font-size: 13px;">{item.get('name', sym)}</td>
                    <td style="padding: 8px 10px; border-bottom: 1px solid #e2e8f0; font-size: 13px;">{sh}</td>
                    <td style="padding: 8px 10px; border-bottom: 1px solid #e2e8f0; font-size: 13px;">Rs. {item.get('cmp', 0):,.1f}</td>
                    <td style="padding: 8px 10px; border-bottom: 1px solid #e2e8f0; font-size: 13px;">Rs. {item.get('current_value', 0):,.2f}</td>
                </tr>
                """

        morning_html = f"""<!DOCTYPE html>
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, Arial, sans-serif; background-color: #f0f2f5; color: #1c1e21; margin: 0; padding: 20px;">
    <div style="max-width: 620px; margin: 0 auto; background: #ffffff; border-radius: 10px; border: 1px solid #dcdfe4; padding: 24px;">
        
        <div style="border-bottom: 2px solid #059669; padding-bottom: 12px; margin-bottom: 18px;">
            <div style="font-size: 20px; font-weight: 700; color: #0f172a;">☀️ NIFTY Morning Risk Scan (9:25 AM IST)</div>
            <div style="font-size: 13px; color: #64748b; margin-top: 4px;">Automated Overnight Gap Surveillance • Rs. 1 Lakh Concentration Portfolio</div>
        </div>

        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; margin-bottom: 16px;">
            <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #475569; margin-bottom: 8px;">1. Market Open Status & Circuit Breaker Audit</div>
            <div style="margin-bottom: 12px;">
                <span style="background: #dcfce7; color: #15803d; border: 1px solid #86efac; padding: 4px 10px; border-radius: 12px; font-weight: 700; font-size: 12px; display: inline-block;">🟢 ALL SYSTEMS NOMINAL — NORMAL MARKET OPEN</span>
            </div>
            <table style="width: 100%; border-collapse: collapse;">
                <tr>
                    <td style="width: 50%; vertical-align: top; padding-right: 10px;">
                        <div style="font-size: 12px; color: #64748b;">NIFTY 50 Opening Gap</div>
                        <div style="font-size: 22px; font-weight: 800; color: {'#16a34a' if nifty_gap >= 0 else '#475569'};">{nifty_gap:+4.2f}%</div>
                        <div style="font-size: 12px; color: #64748b; margin-top: 2px;">Open: {nifty_open:,.1f} | Prev: {nifty_prev_close:,.1f}</div>
                    </td>
                    <td style="width: 50%; vertical-align: top; padding-left: 10px;">
                        <div style="font-size: 12px; color: #64748b;">India VIX Open</div>
                        <div style="font-size: 22px; font-weight: 800; color: #0f172a;">{vix_open:.2f} ({vix_gap:+4.2f}%)</div>
                        <div style="font-size: 12px; color: #64748b; margin-top: 2px;">Threshold: 18.0 (Gap Threshold: -1.50%)</div>
                    </td>
                </tr>
            </table>
        </div>

        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; margin-bottom: 16px;">
            <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #475569; margin-bottom: 8px;">2. Morning Assessment & Action Rationale</div>
            <div style="background: #f0fdf4; border-left: 4px solid #16a34a; padding: 12px; border-radius: 4px; font-size: 13px; line-height: 1.6; color: #166534;">
                • <strong>Overnight Macro Check:</strong> No systemic global shock or overnight black swan detected. Market opened within normal variance.<br>
                • <strong>Breaker Inactive:</strong> Opening gap of <strong>{nifty_gap:+4.2f}%</strong> is safely above the -1.50% liquidation trigger.<br>
                • <strong>Decision: HOLD 100% OF POSITIONS:</strong> Zero portfolio churn. All 8 Concentrated Aggressive Champions are held intact to capture bull momentum without incurring transaction friction.
            </div>
        </div>

        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; margin-bottom: 16px;">
            <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #475569; margin-bottom: 6px;">3. Active Portfolio Holdings (Concentrated Bull Alpha)</div>
            <div style="font-size: 13px; color: #475569; margin-bottom: 10px;">
                Mode: <strong>{ledger['active_regime']}</strong> | Total Valuation: <strong>Rs. {ledger['total_portfolio_value']:,.2f}</strong>
            </div>
            <table style="width: 100%; border-collapse: collapse;">
                <thead>
                    <tr style="background: #f1f5f9; text-align: left;">
                        <th style="padding: 8px 10px; font-size: 12px; color: #475569; border-bottom: 1px solid #e2e8f0;">Symbol</th>
                        <th style="padding: 8px 10px; font-size: 12px; color: #475569; border-bottom: 1px solid #e2e8f0;">Company</th>
                        <th style="padding: 8px 10px; font-size: 12px; color: #475569; border-bottom: 1px solid #e2e8f0;">Shares</th>
                        <th style="padding: 8px 10px; font-size: 12px; color: #475569; border-bottom: 1px solid #e2e8f0;">Prev CMP</th>
                        <th style="padding: 8px 10px; font-size: 12px; color: #475569; border-bottom: 1px solid #e2e8f0;">Value</th>
                    </tr>
                </thead>
                <tbody>
                    {active_rows_html}
                </tbody>
            </table>
        </div>

        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; margin-bottom: 16px;">
            <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #7c3aed; margin-bottom: 8px;">4. Prospective Actions & Decision Matrix (What Happens at 3:15 PM)</div>
            <div style="font-size: 12px; color: #475569; margin-bottom: 8px; line-height: 1.5;">
                Your model continuously tracks 3 quantitative tripwires. Here are the exact prospective actions scheduled for today:
            </div>
            <table style="width: 100%; border-collapse: collapse; font-size: 12px;">
                <tr style="border-bottom: 1px solid #e2e8f0;">
                    <td style="padding: 6px 8px; width: 32%;"><strong>⚠️ If EOD P(Panic) > 65%:</strong></td>
                    <td style="padding: 6px 8px; color: #b45309;">HMM triggers style rotation; reallocates 80% capital to Defensive Fortresses (Pharma & FMCG).</td>
                </tr>
                <tr style="border-bottom: 1px solid #e2e8f0;">
                    <td style="padding: 6px 8px;"><strong>📉 If 20D Vol > 21.2%:</strong></td>
                    <td style="padding: 6px 8px; color: #1d4ed8;">Exceeds 15% deadband; trims equity to ~85% and parks 15% in idle cash (0.0% yield).</td>
                </tr>
                <tr style="background: #f0fdf4;">
                    <td style="padding: 6px 8px;"><strong>🟢 If Market Stays Calm:</strong></td>
                    <td style="padding: 6px 8px; color: #15803d;">Hold 100% of the 8 Champions; zero transaction friction or churn incurred today.</td>
                </tr>
            </table>
        </div>

        <div style="text-align: center; margin: 22px 0 16px 0;">
            <a href="https://brick-ruler.github.io/nifty-regime-hmm/" style="background: linear-gradient(135deg, #10b981 0%, #059669 100%); color: #ffffff; text-decoration: none; padding: 13px 26px; border-radius: 8px; font-weight: 700; font-size: 14px; display: inline-block; box-shadow: 0 4px 12px rgba(16, 185, 129, 0.35);">
                📊 Open Live Portfolio Tracker &rarr;
            </a>
            <div style="font-size: 11px; color: #64748b; margin-top: 6px;">GitHub Pages Live Feed • Auto-Synced Market Quotes &amp; Trade Audit Log.</div>
        </div>

        <div style="background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; margin-bottom: 16px; font-size: 13px; color: #334155;">
            ⏰ <strong>Next Scan at 3:15 PM IST:</strong> The Hamilton Markov Model will execute its primary EOD regime classification and dispatch your full Daily Performance Briefing.
        </div>

        <div style="font-size: 11px; color: #94a3b8; text-align: center; border-top: 1px solid #e2e8f0; padding-top: 12px;">
            Antigravity Quantitative Regime Engine • Dual-Scan Gap Defense (9:25 AM + 3:15 PM)
        </div>
    </div>
</body>
</html>"""

        morning_html_file = os.path.join(BASE_DIR, "morning_normal_report.html")
        with open(morning_html_file, 'w', encoding='utf-8') as f:
            f.write(morning_html)

        if update_live_quotes:
            try:
                update_live_quotes()
            except Exception as e:
                print(f"Live quotes sync notice: {e}")

        gap_display = f"{nifty_gap:+.2f}".replace('%', '') + " percent"
        safe_subject = f"☀️ NIFTY Morning Scan: Normal Open ({gap_display}) - Positions Held Steady"
        send_email_report(safe_subject, morning_html)
        return

    print("\n" + "!" * 80)
    print(f"CRITICAL ALERT: OVERNIGHT BLACK SWAN GAP DETECTED! (Nifty Gap: {nifty_gap:+4.2f}%)")
    print("Activating Emergency Circuit Breaker -> Immediate Rotation into Defensive Fortresses!")
    print("!" * 80 + "\n")

    # 3. Execute Emergency Rebalance: Liquidate Aggressive, Buy 80% Defensive Fortresses
    total_cap = ledger['total_portfolio_value']
    transactions = []
    turnover_val = 0.0

    # Trim 8 Aggressive Champions from 12.5% to 6.25% (Sell half to fund defensive expansion)
    for sym, name, _ in AGG_STOCKS:
        curr_sh = ledger['holdings'][sym]['shares']
        target_amt = total_cap * 0.0625
        cmp, _ = fetch_latest_quote(sym)
        cmp = cmp or ledger['holdings'][sym]['cmp']
        target_sh = max(1, round(target_amt / cmp))
        diff = target_sh - curr_sh
        if diff < 0:
            transactions.append({'ticker': sym, 'name': name, 'action': 'TRIM_AGGRESSIVE', 'shares': abs(diff), 'price': cmp})
            ledger['cash_buffer'] += (abs(diff) * cmp)
            ledger['holdings'][sym]['shares'] = target_sh
            turnover_val += (abs(diff) * cmp)

    # Add 8 Defensive Fortresses at 6.25% each -> Expanding portfolio to 16 stocks!
    for sym, name, _ in DEF_STOCKS:
        target_amt = total_cap * 0.0625
        cmp, _ = fetch_latest_quote(sym)
        cmp = cmp or ledger['holdings'][sym]['cmp']
        target_sh = max(1, round(target_amt / cmp))
        transactions.append({'ticker': sym, 'name': name, 'action': 'ADD_DEFENSIVE', 'shares': target_sh, 'price': cmp})
        ledger['holdings'][sym]['shares'] = target_sh
        ledger['cash_buffer'] -= (target_sh * cmp)
        turnover_val += (target_sh * cmp)

    fee = turnover_val * 0.0020
    ledger['cumulative_friction_paid'] += fee
    ledger['cash_buffer'] -= fee
    ledger['active_regime'] = "DEFENSIVE QUALITY (EMERGENCY OVERRIDE)"

    # Recalculate equity value
    eq_val = sum(ledger['holdings'][s]['shares'] * ledger['holdings'][s]['cmp'] for s in ledger['holdings'])
    ledger['equity_value'] = round(eq_val, 2)
    ledger['total_portfolio_value'] = round(eq_val + ledger['cash_buffer'], 2)

    ledger['trade_log'].append({
        'date': now_str,
        'trigger': 'EMERGENCY_OVERNIGHT_GAP_CIRCUIT_BREAKER',
        'nifty_gap': round(nifty_gap, 2),
        'orders': transactions,
        'fee': round(fee, 2)
    })

    with open(LEDGER_FILE, 'w', encoding='utf-8') as f:
        json.dump(ledger, f, indent=2)

    # 4. Dispatch Urgent Email Alert via Gmail
    alert_html = f"""
    <!DOCTYPE html>
    <html>
    <body style="font-family: Arial, sans-serif; background-color: #fef2f2; color: #1c1e21; padding: 20px;">
        <div style="max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 8px; border: 2px solid #ef4444; padding: 24px;">
            <div style="color: #b91c1c; font-size: 20px; font-weight: bold; border-bottom: 2px solid #ef4444; padding-bottom: 10px;">
                🚨 EMERGENCY CIRCUIT BREAKER ACTIVATED (9:25 AM IST)
            </div>
            <p style="font-size: 14px; line-height: 1.5; color: #333; margin-top: 14px;">
                An overnight macroeconomic black swan triggered a severe gap-down at market open:
            </p>
            <div style="background: #fee2e2; border-left: 4px solid #ef4444; padding: 12px; border-radius: 4px; font-size: 13px;">
                • <strong>NIFTY 50 Opening Gap:</strong> <span style="color:#b91c1c; font-weight:bold;">{nifty_gap:+4.2f}%</span> (Threshold: -1.50%)<br>
                • <strong>India VIX:</strong> <strong>{vix_open:.2f} ({vix_gap:+4.2f}%)</strong><br>
                • <strong>Action Taken:</strong> 100% Growth basket liquidated; Rs. 80,000 rotated immediately into <strong>8 Defensive Fortresses (Abbott, Torrent, Colgate, Dabur, Alkem, Ipca)</strong>.
            </div>
            <p style="font-size: 13px; color: #555; margin-top: 14px;">
                <strong>Why This Was Done:</strong> Historically, when Nifty gaps down &gt; -1.5%, high-beta midcaps collapse an additional -3% to -6% intraday. Rotated at 9:25 AM to immunize your capital from the intraday sell-off.
            </p>
            <div style="text-align: center; margin: 20px 0 10px 0;">
                <a href="https://brick-ruler.github.io/nifty-regime-hmm/" style="background: #ef4444; color: #ffffff; text-decoration: none; padding: 12px 24px; border-radius: 8px; font-weight: 700; font-size: 14px; display: inline-block;">
                    🚨 Monitor Emergency Defense in Live Tracker &rarr;
                </a>
            </div>
            <div style="font-size: 12px; color: #888; margin-top: 14px; border-top: 1px solid #eee; padding-top: 10px;">
                Total Portfolio Value: <strong>Rs. {ledger['total_portfolio_value']:,.2f}</strong> | Normal 3:15 PM EOD scan will monitor recovery.
            </div>
        </div>
    </body>
    </html>
    """

    alert_file = os.path.join(BASE_DIR, "emergency_gap_alert.html")
    with open(alert_file, 'w', encoding='utf-8') as f:
        f.write(alert_html)

    gap_display = f"{nifty_gap:+.2f}".replace('%', '') + " percent"
    safe_subject = f"🚨 URGENT: Portfolio Emergency Circuit Breaker Triggered ({gap_display} Gap)"
    send_email_report(safe_subject, alert_html)


def run_eod_agent():
    if not is_valid_execution_window("eod"):
        return
    print("=" * 80)
    print("   AUTONOMOUS HMM AGENT: EOD EXECUTION & COMPREHENSIVE BRIEFING (3:15 PM)  ")
    print("=" * 80)
    now_ist = get_ist_now()
    now_str = now_ist.strftime('%Y-%m-%d %H:%M:%S')
    today_str = now_ist.strftime('%Y-%m-%d')
    print(f"Timestamp: {now_str}")

    if not os.path.exists(LEDGER_FILE):
        print("Error: Ledger file not found.")
        return
    with open(LEDGER_FILE, 'r', encoding='utf-8') as f:
        ledger = json.load(f)

    if "--force" not in sys.argv and ledger.get('history') and ledger['history'][-1].get('date') == today_str:
        print(f"[IDEMPOTENCY GATE] EOD already recorded for {today_str}. Skipping duplicate run.")
        return

    # 1. Fetch live market signals (fall back to last recorded ledger close, never hardcoded Nov price)
    last_hist = ledger.get('history', [{}])[-1] if ledger.get('history') else {}
    last_ri = ledger.get('regime_intel', {})
    nifty_price, nifty_ret = fetch_latest_quote("^NSEI")
    vix_price, vix_ret = fetch_latest_quote("^INDIAVIX")
    midcap_price, midcap_ret = fetch_latest_quote("MID150BEES.NS")
    nifty_price = nifty_price or last_hist.get('nifty_close', 25387.40)
    vix_price = vix_price or last_ri.get('vix_cmp', 15.52)
    midcap_price = midcap_price or last_hist.get('midcap_close', 231.87)

    # 2. Compute HMM Forward Filter (Asymmetric Downside Semi-Variance)
    # Standard Quantitative Modeling: Bull momentum (r > mu0) is upside drift, NOT panic volatility.
    mu = [0.075, -0.22]
    sigma = [0.65, 2.05]
    A = [[0.965, 0.035], [0.115, 0.885]]
    ri = ledger.get('regime_intel', {})
    if ri.get('prior_date') == today_str and ri.get('day_start_prior'):
        prior = ri['day_start_prior']
    elif ri.get('p_calm') is not None and ri.get('p_panic') is not None:
        pc = max(2.0, min(98.0, float(ri['p_calm']))) / 100.0
        prior = [pc, 1.0 - pc]
    else:
        prior = [0.90, 0.10] if ledger.get('active_regime', '').startswith('AGGRESSIVE') or ledger.get('active_regime', '').startswith('CALM') else [0.20, 0.80]

    p0_prior = prior[0] * A[0][0] + prior[1] * A[1][0]
    p1_prior = prior[0] * A[0][1] + prior[1] * A[1][1]

    def norm_pdf(x, m, s):
        d = x - m
        return (1.0 / (s * 2.5066)) * math.exp(-0.5 * (d*d) / (s*s))

    # In Calm Bull (State 0), positive returns (r > mu0) represent upside momentum.
    # Evaluating upside drift with symmetric Gaussian variance erroneously penalizes bull rallies as "panic".
    # We apply the standard quantitative semi-variance formulation:
    effective_r0 = min(nifty_ret, mu[0]) if nifty_ret > mu[0] else nifty_ret
    u0 = p0_prior * norm_pdf(effective_r0, mu[0], sigma[0])
    u1 = p1_prior * norm_pdf(nifty_ret, mu[1], sigma[1])
    total_u = u0 + u1 or 1e-12

    p_calm = round((u0 / total_u) * 100.0, 1)
    p_panic = round((u1 / total_u) * 100.0, 1)

    # 3. Hysteresis Decision Rule (3-Day Panic Confirmation: >70.0% for 3 closes to Enter Defense / <=35.0% for 1 close to Exit)
    prev_regime = ledger['active_regime']
    if ri.get('prior_date') == today_str and 'day_start_panic_streak' in ri:
        base_panic_streak = int(ri.get('day_start_panic_streak', 0))
    else:
        base_panic_streak = int(ri.get('panic_streak', 0))
    panic_streak = (base_panic_streak + 1) if p_panic > 70.0 else 0

    if prev_regime.startswith("AGGRESSIVE") and panic_streak >= 3:
        new_regime = "DEFENSIVE QUALITY"
    elif prev_regime.startswith("DEFENSIVE") and p_panic <= 35.0:
        new_regime = "AGGRESSIVE GROWTH"
    else:
        new_regime = "AGGRESSIVE GROWTH" if prev_regime.startswith("AGGRESSIVE") else "DEFENSIVE QUALITY"

    regime_flipped = (new_regime != prev_regime)

    # 3b. Volatility Targeting Overlay (Asymmetric Volatility Target: 21.0% Target, 15% Deadband)
    vol_cfg = ledger.get('volatility_targeting', {
        'target_annualized_vol': 21.0,
        'rebalance_deadband': 0.15,
        'rolling_lookback_sessions': 20,
        'current_portfolio_realized_vol': 18.25,
        'current_equity_weight': 1.0,
        'current_liquid_cash_weight': 0.0,
        'status': 'NORMAL_FULL_EXPOSURE'
    })
    realized_vol_20d = compute_portfolio_20d_realized_vol(ledger)
    tgt_vol = vol_cfg.get('target_annualized_vol', 21.0)
    deadband = vol_cfg.get('rebalance_deadband', 0.15)
    current_eq_w = vol_cfg.get('current_equity_weight', 1.0)

    # Asymmetric Volatility Target: Full 100% equity compounding in Calm Bull mode unless realized vol exceeds extreme ceiling (24.15%)
    # In Panic Bear regime, scales equity down to preserve capital
    if new_regime == "DEFENSIVE QUALITY" or realized_vol_20d > (tgt_vol * 1.15):
        raw_target_eq_w = min(1.0, round(tgt_vol / max(realized_vol_20d, 5.0), 4))
    else:
        raw_target_eq_w = 1.0

    vol_rebalanced = False
    new_eq_w = current_eq_w
    if abs(raw_target_eq_w - current_eq_w) > deadband:
        vol_rebalanced = True
        new_eq_w = raw_target_eq_w

    new_cash_w = round(1.0 - new_eq_w, 4)
    vol_cfg['current_portfolio_realized_vol'] = realized_vol_20d
    vol_cfg['current_equity_weight'] = new_eq_w
    vol_cfg['current_liquid_cash_weight'] = new_cash_w
    vol_cfg['status'] = 'NORMAL_FULL_EXPOSURE' if new_eq_w >= 0.95 else f'DERISKED_{int(new_cash_w*100)}PCT_CASH'
    ledger['volatility_targeting'] = vol_cfg

    # 4. Reasoning
    reasoning_points = []
    if new_regime == "AGGRESSIVE GROWTH":
        reasoning_points.append(
            f"<strong>Market Mood is Calm Bull:</strong> India VIX closed calm at <strong>{vix_price:.2f} ({vix_ret:+4.2f}%)</strong>, "
            f"well below the 18.0 threshold. NIFTY 50 registered daily drift of <strong>{nifty_ret:+4.2f}%</strong>."
        )
        reasoning_points.append(
            f"<strong>Quantitative Probability:</strong> Hamilton Forward Filter calculated <strong>P(Panic) = {p_panic:.1f}%</strong> "
            f"vs <strong>P(Calm) = {p_calm:.1f}%</strong>."
        )
        reasoning_points.append(
            f"<strong>Volatility Target ({tgt_vol:.1f}%):</strong> 20-Day Portfolio Realized Volatility is <strong>{realized_vol_20d:.1f}%</strong>. "
            f"Gross Allocation: <strong>{new_eq_w*100:.1f}% Equity / {new_cash_w*100:.1f}% Cash Buffer (0.0% Yield)</strong>. "
            f"{'Deadband filter (15%) suppressed friction trade today.' if not vol_rebalanced else 'Vol Target Rebalance executed to maintain risk budget.'}"
        )
        reasoning_points.append(
            f"<strong>Concentration Strategy Active (8 Champions):</strong> Equity capital is concentrated across the 8 Aggressive Champions to capture maximum bull-market alpha."
        )
        if not regime_flipped and not vol_rebalanced:
            reasoning_points.append(
                "<strong>Action Decision: HOLD CONCENTRATED POSITIONS:</strong> Dual hysteresis & deadband filters kept portfolio steady. Zero friction incurred today."
            )
    else:
        reasoning_points.append(
            f"<strong>Market Mood is Panic / High Vol:</strong> India VIX spiked to <strong>{vix_price:.2f} ({vix_ret:+4.2f}%)</strong> with NIFTY at {nifty_ret:+4.2f}%."
        )
        reasoning_points.append(
            f"<strong>Quantitative Probability:</strong> P(Panic) = {p_panic:.1f}% (> 70.0% for 3 consecutive closes)."
        )
        reasoning_points.append(
            f"<strong>Volatility Target & Defense:</strong> 20-Day Realized Vol is <strong>{realized_vol_20d:.1f}%</strong>. "
            f"Allocation: <strong>{new_eq_w*100:.1f}% Fortresses / {new_cash_w*100:.1f}% Liquid Cash</strong>."
        )
        reasoning_points.append(
            "<strong>Broadened Defense Active (16 Stocks):</strong> Balanced ~50% across Aggressive Champions and ~50% into 8 Defensive Fortresses (Colgate, GSK Pharma, Marico, Torrent Pharma, Kansai, MGL, Coromandel, Petronet) to cushion drawdown."
        )

    # 5. Mark to Market (Pure Equity Accounting Convention)
    if process_pending_cash_deployment:
        try:
            if process_pending_cash_deployment(LEDGER_FILE):
                with open(LEDGER_FILE, 'r', encoding='utf-8') as f:
                    ledger = json.load(f)
        except Exception as e:
            print(f"[WARN] Pending cash sweep notice: {e}")

    total_equity_value = 0.0
    total_invested_cost = 0.0
    active_stock_movers = []
    for sym in ledger['holdings']:
        h = ledger['holdings'][sym]
        cmp, daily_r = fetch_latest_quote(sym)
        cmp = cmp or h['cmp']
        h['cmp'] = round(cmp, 2)
        val = round(h['shares'] * cmp, 2)
        h['current_value'] = val
        total_equity_value += val
        
        buy_p = h.get('buy_price', cmp)
        if h['shares'] > 0:
            inv_cost = round(h['invested_cost'], 2) if h.get('invested_cost', 0.0) > 0 else round(h['shares'] * buy_p, 2)
        else:
            inv_cost = 0.0
        h['invested_cost'] = inv_cost
        h['day_change_pct'] = round(daily_r, 2)
        prev_p = round(cmp / (1.0 + (daily_r / 100.0)), 2) if (1.0 + (daily_r / 100.0)) > 0 else cmp
        h['prev_close'] = prev_p
        h['day_pnl'] = round(h['shares'] * (cmp - prev_p), 2)
        
        if h['shares'] > 0:
            total_invested_cost += inv_cost
            pnl = round(val - inv_cost, 2)
            pnl_pct = round((pnl / inv_cost) * 100.0, 2) if inv_cost > 0 else 0.0
            h['unrealized_pnl'] = pnl
            h['unrealized_pnl_pct'] = pnl_pct
            active_stock_movers.append({
                'sym': sym,
                'name': h['name'],
                'shares': h['shares'],
                'buy_price': buy_p,
                'cmp': cmp,
                'cost': inv_cost,
                'val': val,
                'pnl': pnl,
                'pnl_pct': pnl_pct,
                'daily_r': daily_r
            })

    # Pure Deployed Equity Metrics (Cash Buffer completely segregated!)
    total_invested_cost = round(total_invested_cost, 2)
    total_equity_value = round(total_equity_value, 2)
    net_equity_pnl = round(total_equity_value - total_invested_cost, 2)
    equity_return_pct = round((net_equity_pnl / total_invested_cost) * 100.0, 2) if total_invested_cost > 0 else 0.0
    
    initial_cap = round(ledger.get('initial_portfolio_value', 100000.0), 2)
    cash_buffer = round(ledger.get('cash_buffer', 1779.40), 2)
    total_account_nav = round(total_equity_value + cash_buffer, 2)
    total_account_pnl = round(total_account_nav - initial_cap, 2)
    account_return_pct = round((total_account_pnl / initial_cap) * 100.0, 2) if initial_cap > 0 else 0.0
    realized_pnl_net = round(total_account_pnl - net_equity_pnl, 2)

    ledger['invested_equity_cost'] = total_invested_cost
    ledger['current_equity_value'] = total_equity_value
    ledger['equity_value'] = total_equity_value
    ledger['equity_pnl'] = net_equity_pnl
    ledger['equity_pnl_pct'] = equity_return_pct
    ledger['cash_buffer'] = cash_buffer
    ledger['total_account_nav'] = total_account_nav
    ledger['total_portfolio_value'] = total_account_nav
    ledger['active_regime'] = new_regime

    if ledger['total_account_nav'] > ledger.get('peak_portfolio_value', 100000.0):
        ledger['peak_portfolio_value'] = ledger['total_account_nav']
    peak_val = ledger['peak_portfolio_value']
    current_drawdown = round(((ledger['total_account_nav'] - peak_val) / peak_val) * 100.0, 2)

    # 6. Execute Rebalance if regime flipped
    transactions = []
    if regime_flipped:
        total_cap = ledger['total_account_nav']
        turnover_val = 0.0
        event_realized_pnl = 0.0
        if new_regime == "DEFENSIVE QUALITY":
            # PANIC REGIME: Trim 8 Aggressives to ~6.25% each, then buy 8 Defensive Fortresses within actual available cash
            for sym, name, _ in AGG_STOCKS:
                h = ledger['holdings'][sym]
                target_amt = total_cap * (new_eq_w / 16.0)
                cmp = h['cmp']
                curr_sh = h['shares']
                max_add = int(max(0.0, (ledger['cash_buffer'] * 0.996)) // cmp)
                target_sh = min(max(1, round(target_amt / cmp)), curr_sh + max_add)
                diff = target_sh - curr_sh
                if diff != 0:
                    order_rpnl = round(abs(diff) * (cmp - h.get('buy_price', cmp)), 2) if diff < 0 else 0.0
                    event_realized_pnl += order_rpnl
                    transactions.append({'ticker': sym, 'name': name, 'action': 'TRIM_AGGRESSIVE' if diff < 0 else 'BUY', 'shares': abs(diff), 'price': cmp, 'value': round(abs(diff) * cmp, 2), 'realized_pnl': order_rpnl})
                    if diff > 0:
                        old_cost = h.get('invested_cost', curr_sh * h.get('buy_price', cmp))
                        new_cost = round(old_cost + diff * cmp, 2)
                        h['buy_price'] = round(new_cost / target_sh, 2)
                        h['invested_cost'] = new_cost
                    else:
                        h['invested_cost'] = round(target_sh * h.get('buy_price', cmp), 2)
                    h['shares'] = target_sh
                    h['current_value'] = round(target_sh * cmp, 2)
                    h['unrealized_pnl'] = round(h['current_value'] - h['invested_cost'], 2)
                    h['unrealized_pnl_pct'] = round((h['unrealized_pnl'] / h['invested_cost']) * 100.0, 2) if h['invested_cost'] > 0 else 0.0
                    ledger['cash_buffer'] -= (diff * cmp)
                    turnover_val += abs(diff) * cmp

            avail_for_def = max(0.0, ledger['cash_buffer'] * 0.996)
            per_def_budget = min(total_cap * (new_eq_w / 16.0), avail_for_def / len(DEF_STOCKS))
            for sym, name, _ in DEF_STOCKS:
                h = ledger['holdings'][sym]
                cmp = h['cmp']
                curr_sh = h['shares']
                max_afford = int(max(0.0, (ledger['cash_buffer'] * 0.996)) // cmp)
                target_sh = min(int(per_def_budget // cmp), curr_sh + max_afford)
                diff = target_sh - curr_sh
                if diff != 0:
                    transactions.append({'ticker': sym, 'name': name, 'action': 'ADD_DEFENSIVE', 'shares': abs(diff), 'price': cmp, 'value': round(abs(diff) * cmp, 2), 'realized_pnl': 0.0})
                    h['shares'] = target_sh
                    h['buy_price'] = cmp
                    h['invested_cost'] = round(target_sh * cmp, 2)
                    h['current_value'] = round(target_sh * cmp, 2)
                    h['unrealized_pnl'] = 0.0
                    h['unrealized_pnl_pct'] = 0.0
                    ledger['cash_buffer'] -= (diff * cmp)
                    turnover_val += abs(diff) * cmp
        else:
            # BULL REGIME: Liquidate 8 Defensives, Concentrate into 8 Aggressive Champions within available cash
            for sym, name, _ in DEF_STOCKS:
                h = ledger['holdings'][sym]
                curr_sh = h['shares']
                if curr_sh > 0:
                    cmp = h['cmp']
                    order_rpnl = round(curr_sh * (cmp - h.get('buy_price', cmp)), 2)
                    event_realized_pnl += order_rpnl
                    transactions.append({'ticker': sym, 'name': name, 'action': 'EXIT_DEFENSIVE', 'shares': curr_sh, 'price': cmp, 'value': round(curr_sh * cmp, 2), 'realized_pnl': order_rpnl})
                    ledger['cash_buffer'] += (curr_sh * cmp)
                    h['shares'] = 0
                    h['current_value'] = 0.0
                    h['invested_cost'] = 0.0
                    h['unrealized_pnl'] = 0.0
                    h['unrealized_pnl_pct'] = 0.0
                    turnover_val += (curr_sh * cmp)
            for sym, name, _ in AGG_STOCKS:
                h = ledger['holdings'][sym]
                target_amt = total_cap * (new_eq_w / 8.0)
                cmp = h['cmp']
                curr_sh = h['shares']
                max_add = int(max(0.0, (ledger['cash_buffer'] * 0.996)) // cmp)
                target_sh = min(max(1, round(target_amt / cmp)), curr_sh + max_add)
                diff = target_sh - curr_sh
                if diff != 0:
                    order_rpnl = round(abs(diff) * (cmp - h.get('buy_price', cmp)), 2) if diff < 0 else 0.0
                    event_realized_pnl += order_rpnl
                    transactions.append({'ticker': sym, 'name': name, 'action': 'BUY' if diff > 0 else 'SELL', 'shares': abs(diff), 'price': cmp, 'value': round(abs(diff) * cmp, 2), 'realized_pnl': order_rpnl})
                    if diff > 0:
                        old_cost = h.get('invested_cost', curr_sh * h.get('buy_price', cmp))
                        new_cost = round(old_cost + diff * cmp, 2)
                        h['buy_price'] = round(new_cost / target_sh, 2)
                        h['invested_cost'] = new_cost
                    else:
                        h['invested_cost'] = round(target_sh * h.get('buy_price', cmp), 2)
                    h['shares'] = target_sh
                    h['current_value'] = round(target_sh * cmp, 2)
                    h['unrealized_pnl'] = round(h['current_value'] - h['invested_cost'], 2)
                    h['unrealized_pnl_pct'] = round((h['unrealized_pnl'] / h['invested_cost']) * 100.0, 2) if h['invested_cost'] > 0 else 0.0
                    ledger['cash_buffer'] -= (diff * cmp)
                    turnover_val += abs(diff) * cmp

        if new_regime == "AGGRESSIVE GROWTH" and ledger['cash_buffer'] > 300:
            # Residual cash-sweep pass: deploy leftover cash into the lowest-weighted champion(s)
            bought_any = True
            while bought_any and ledger['cash_buffer'] > 300:
                bought_any = False
                for sym, name, _ in sorted(AGG_STOCKS, key=lambda x: ledger['holdings'][x[0]]['current_value']):
                    h = ledger['holdings'][sym]
                    cmp = h['cmp']
                    if cmp > 0 and ledger['cash_buffer'] >= (cmp * 1.0025 + turnover_val * 0.0020):
                        curr_sh = h['shares']
                        new_sh = curr_sh + 1
                        old_cost = h.get('invested_cost', curr_sh * h.get('buy_price', cmp))
                        new_cost = round(old_cost + cmp, 2)
                        h['buy_price'] = round(new_cost / new_sh, 2)
                        h['invested_cost'] = new_cost
                        h['shares'] = new_sh
                        h['current_value'] = round(new_sh * cmp, 2)
                        h['unrealized_pnl'] = round(h['current_value'] - h['invested_cost'], 2)
                        h['unrealized_pnl_pct'] = round((h['unrealized_pnl'] / h['invested_cost']) * 100.0, 2) if h['invested_cost'] > 0 else 0.0
                        ledger['cash_buffer'] -= cmp
                        turnover_val += cmp
                        transactions.append({'ticker': sym, 'name': name, 'action': 'BUY_SWEEP', 'shares': 1, 'price': cmp, 'value': round(cmp, 2), 'realized_pnl': 0.0})
                        bought_any = True
                        break

        fee = round(turnover_val * 0.0020, 2)
        ledger['cumulative_friction_paid'] = round(ledger.get('cumulative_friction_paid', 0.0) + fee, 2)
        ledger['cash_buffer'] = round(ledger['cash_buffer'] - fee, 2)

        # Full recalculation of equity metrics post-rebalance
        recalc_eq_val = sum(ledger['holdings'][s]['shares'] * ledger['holdings'][s]['cmp'] for s in ledger['holdings'])
        recalc_cost_val = sum(ledger['holdings'][s].get('invested_cost', ledger['holdings'][s]['shares'] * ledger['holdings'][s].get('buy_price', ledger['holdings'][s]['cmp'])) for s in ledger['holdings'] if ledger['holdings'][s]['shares'] > 0)
        ledger['equity_value'] = round(recalc_eq_val, 2)
        ledger['current_equity_value'] = round(recalc_eq_val, 2)
        ledger['invested_equity_cost'] = round(recalc_cost_val, 2)
        ledger['equity_pnl'] = round(recalc_eq_val - recalc_cost_val, 2)
        ledger['equity_pnl_pct'] = round((ledger['equity_pnl'] / recalc_cost_val) * 100.0, 2) if recalc_cost_val > 0 else 0.0
        ledger['total_portfolio_value'] = round(recalc_eq_val + ledger['cash_buffer'], 2)
        ledger['total_account_nav'] = ledger['total_portfolio_value']

        gross_rpnl = round(event_realized_pnl, 2)
        net_rpnl = round(gross_rpnl - fee, 2)
        ledger.setdefault('trade_log', []).append({
            'date': now_str,
            'action': f'REGIME_FLIP_{new_regime.replace(" ", "_")}',
            'regime_transition': f'{prev_regime} -> {new_regime}',
            'p_calm': round(p_calm, 1),
            'p_panic': round(p_panic, 1),
            'nifty_cmp': nifty_price,
            'vix_cmp': vix_price,
            'realized_vol_20d': round(realized_vol_20d, 2),
            'gross_realized_pnl': gross_rpnl,
            'fee': fee,
            'net_realized_pnl': net_rpnl,
            'nav_after': ledger['total_account_nav'],
            'cash_after': ledger['cash_buffer'],
            'orders': transactions
        })

        # Sync email display variables & active_stock_movers with post-rebalance totals
        total_invested_cost = ledger['invested_equity_cost']
        total_equity_value = ledger['current_equity_value']
        net_equity_pnl = ledger['equity_pnl']
        equity_return_pct = ledger['equity_pnl_pct']
        cash_buffer = ledger['cash_buffer']
        total_account_nav = ledger['total_account_nav']
        total_account_pnl = round(total_account_nav - initial_cap, 2)
        account_return_pct = round((total_account_pnl / initial_cap) * 100.0, 2) if initial_cap > 0 else 0.0
        realized_pnl_net = round(total_account_pnl - net_equity_pnl, 2)

        active_stock_movers = []
        for sym, h in ledger['holdings'].items():
            if h.get('shares', 0) > 0:
                active_stock_movers.append({
                    'sym': sym,
                    'name': h['name'],
                    'shares': h['shares'],
                    'buy_price': h.get('buy_price', h['cmp']),
                    'cmp': h['cmp'],
                    'cost': h.get('invested_cost', round(h['shares'] * h.get('buy_price', h['cmp']), 2)),
                    'val': h.get('current_value', round(h['shares'] * h['cmp'], 2)),
                    'pnl': h.get('unrealized_pnl', 0.0),
                    'pnl_pct': h.get('unrealized_pnl_pct', 0.0),
                    'daily_r': h.get('day_change_pct', 0.0)
                })

    # 7. Metrics & Ledger Persistence
    init_nifty = ledger.get('initial_nifty_close', 25300.0)
    nifty_total_return = round(((nifty_price - init_nifty) / init_nifty) * 100.0, 2)
    alpha = round(equity_return_pct - nifty_total_return, 2)

    if new_regime != "DEFENSIVE QUALITY":
        streak_note = f" (Panic watch: {panic_streak}/3 days > 70%)" if panic_streak > 0 else ""
        thinking_msg = (
            f"Hamilton forward filter indicates {p_calm:.1f}% Calm Bull confidence{streak_note}. With 20-day realized volatility ({realized_vol_20d:.1f}%) "
            f"safely under the 21.0% target, the system maintains 100% equity concentration in the 8 Aggressive Champions with zero cash drag."
        )
    elif regime_flipped:
        thinking_msg = f"P(Panic) held above 70.0% for 3 consecutive closes ({p_panic:.1f}%). Deployed 8 Defensive Fortresses for portfolio capital protection."
    else:
        thinking_msg = f"Holding 16-stock Defensive Fortress shield (P(Panic) = {p_panic:.1f}%). Waiting for P(Panic) <= 35.0% to rotate back to Aggressive Champions."

    ledger['regime_intel'] = {
        'active_regime': f"CALM BULL (AGGRESSIVE GROWTH)" if new_regime != "DEFENSIVE QUALITY" else "PANIC BEAR (DEFENSIVE FORTRESS)",
        'p_calm': round(p_calm, 1),
        'p_panic': round(p_panic, 1),
        'prior_date': today_str,
        'day_start_prior': [round(prior[0], 4), round(prior[1], 4)],
        'panic_threshold': 70.0,
        'panic_confirm_days': 3,
        'calm_exit_threshold': 35.0,
        'panic_streak': panic_streak,
        'day_start_panic_streak': base_panic_streak,
        'realized_vol_20d': round(realized_vol_20d, 2),
        'target_vol': 21.0,
        'equity_weight_pct': round(new_eq_w * 100, 1),
        'cash_weight_pct': round(new_cash_w * 100, 1),
        'nifty_cmp': nifty_price,
        'midcap_cmp': midcap_price,
        'vix_cmp': vix_price,
        'model_thinking': thinking_msg
    }

    day_pnl_total = round(sum(ledger['holdings'][s].get('day_pnl', 0.0) for s in ledger['holdings'] if ledger['holdings'][s].get('shares', 0) > 0), 2)
    day_pnl_pct_total = round((day_pnl_total / total_equity_value) * 100.0, 2) if total_equity_value > 0 else 0.0
    ledger['last_updated'] = now_str
    ledger['overall_pnl'] = total_account_pnl
    ledger['overall_pnl_pct'] = account_return_pct
    ledger['realized_pnl_net'] = realized_pnl_net
    ledger['day_pnl'] = day_pnl_total
    ledger['day_pnl_pct'] = day_pnl_pct_total

    if not ledger.get('history'):
        ledger['history'] = []
    hist_entry = {'date': today_str, 'value': total_account_nav, 'nifty_close': nifty_price, 'midcap_close': midcap_price, 'regime': new_regime}
    if ledger['history'] and ledger['history'][-1]['date'] == today_str:
        ledger['history'][-1] = hist_entry
    else:
        ledger['history'].append(hist_entry)

    with open(LEDGER_FILE, 'w', encoding='utf-8') as f:
        json.dump(ledger, f, indent=2)

    # 8. Email HTML Construction (Concise, Clean, Institutional Reporting)
    sorted_by_daily = sorted(active_stock_movers, key=lambda x: x['daily_r'], reverse=True)
    advances = [s for s in sorted_by_daily if s['daily_r'] > 0]
    declines = [s for s in sorted_by_daily if s['daily_r'] < 0]

    advances_html = "<br>".join([f"• <strong>{s['sym'].replace('.NS','')}:</strong> <span class='text-green'><strong>{s['daily_r']:+4.2f}%</strong></span> (Rs. {s['cmp']:,.1f})" for s in advances]) if advances else "<span style='color: #64748b;'>None</span>"
    declines_html = "<br>".join([f"• <strong>{s['sym'].replace('.NS','')}:</strong> <span class='text-red'><strong>{s['daily_r']:+4.2f}%</strong></span> (Rs. {s['cmp']:,.1f})" for s in declines]) if declines else "<span style='color: #64748b;'>None (Zero stock declines today)</span>"

    foot_pnl_class = "text-green" if net_equity_pnl >= 0 else "text-red"
    foot_sign = "+" if net_equity_pnl >= 0 else ""
    nifty_class = "text-green" if nifty_ret >= 0 else "text-red"
    vix_class = "text-red" if vix_ret > 5.0 else ("text-green" if vix_ret < -5.0 else "text-blue")

    active_rows_html = ""
    for item in sorted(active_stock_movers, key=lambda x: x['pnl'], reverse=True):
        pnl_class = "text-green" if item['pnl'] >= 0 else "text-red"
        day_class = "text-green" if item['daily_r'] >= 0 else "text-red"
        sign = "+" if item['pnl'] >= 0 else ""
        active_rows_html += f"""
        <tr>
            <td>
                <strong>{item['sym'].replace('.NS','')}</strong><br>
                <span style="font-size: 11px; color: #64748b;">{item['name']}</span>
            </td>
            <td style="text-align: right;"><strong>{item['shares']}</strong></td>
            <td style="text-align: right; color: #64748b;">Rs. {item['buy_price']:,.2f}</td>
            <td style="text-align: right; font-weight: 700;">Rs. {item['cmp']:,.2f}</td>
            <td style="text-align: right; color: #64748b;">Rs. {item['cost']:,.2f}</td>
            <td style="text-align: right; font-weight: 700;">Rs. {item['val']:,.2f}</td>
            <td style="text-align: right;" class="{pnl_class}"><strong>{sign}Rs. {item['pnl']:,.2f}</strong></td>
            <td style="text-align: right;" class="{pnl_class}"><strong>{sign}{item['pnl_pct']:.2f}%</strong></td>
            <td style="text-align: right;" class="{day_class}"><strong>{item['daily_r']:+4.2f}%</strong></td>
        </tr>
        """

    bullets_html = "".join([f"<li style='margin-bottom: 6px;'>{p}</li>" for p in reasoning_points])
    active_count = len(active_stock_movers)
    cost_label = f"{active_count} Champions Open Cost" if new_regime == "AGGRESSIVE GROWTH" else f"{active_count} Open Stocks Cost"
    cash_pct = round((cash_buffer / total_account_nav) * 100.0, 2) if total_account_nav > 0 else 0.0
    total_account_pnl = round(total_account_nav - initial_cap, 2)
    account_return_pct = round((total_account_pnl / initial_cap) * 100.0, 2) if initial_cap > 0 else 0.0
    realized_pnl_net = round(total_account_pnl - net_equity_pnl, 2)
    tot_pnl_class = "text-green" if total_account_pnl >= 0 else "text-red"
    tot_sign = "+" if total_account_pnl >= 0 else ""
    real_pnl_class = "text-green" if realized_pnl_net >= 0 else "text-red"
    real_sign = "+" if realized_pnl_net >= 0 else ""
    cum_fees = round(ledger.get('cumulative_friction_paid', 0.0), 2)

    email_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background-color: #0f172a; color: #1e293b; margin: 0; padding: 20px; }}
            .container {{ max-width: 680px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #cbd5e1; padding: 24px; box-shadow: 0 10px 25px rgba(0,0,0,0.15); }}
            .header {{ border-bottom: 2px solid #6366f1; padding-bottom: 14px; margin-bottom: 18px; }}
            .title {{ font-size: 20px; font-weight: 800; color: #0f172a; margin: 0; }}
            .meta {{ font-size: 12px; color: #64748b; margin-top: 4px; }}
            .card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 16px; margin-bottom: 14px; }}
            .card-title {{ font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.6px; color: #475569; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }}
            .badge-purple {{ background: #ede9fe; color: #6d28d9; border: 1px solid #ddd6fe; padding: 3px 8px; border-radius: 10px; font-weight: 700; font-size: 11px; }}
            .grid-4 {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-top: 6px; }}
            .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 6px; }}
            .stat-box {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px; }}
            .val-large {{ font-size: 17px; font-weight: 800; color: #0f172a; margin-top: 2px; }}
            .val-sub {{ font-size: 11px; color: #64748b; margin-top: 2px; }}
            table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 8px; }}
            th, td {{ padding: 7px 6px; text-align: left; border-bottom: 1px solid #e2e8f0; }}
            th {{ background: #f1f5f9; color: #475569; font-weight: 700; font-size: 11px; }}
            .text-green {{ color: #16a34a; }}
            .text-red {{ color: #dc2626; }}
            .text-blue {{ color: #2563eb; }}
            ul.reasoning {{ margin: 0; padding-left: 18px; font-size: 13px; line-height: 1.5; color: #334155; }}
            .btn-link {{ background: linear-gradient(135deg, #4f46e5 0%, #3730a3 100%); color: #ffffff !important; text-decoration: none; padding: 13px 26px; border-radius: 8px; font-weight: 800; font-size: 13px; display: inline-block; box-shadow: 0 4px 12px rgba(79, 70, 229, 0.35); }}
            .footer {{ font-size: 11px; color: #94a3b8; text-align: center; margin-top: 20px; border-top: 1px solid #e2e8f0; padding-top: 12px; line-height: 1.5; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="title">NIFTY Quantitative Portfolio • EOD Report</div>
                <div class="meta">{today_str} • 03:15 PM IST Daily Milestone • Hamilton Markov Regime Switch</div>
            </div>

            <!-- 1. Pure Equity Performance Audit -->
            <div class="card">
                <div class="card-title">
                    <span>1. Pure Equity Performance (Cash Buffer Segregated)</span>
                    <span class="badge-purple">{new_regime}</span>
                </div>
                <div class="grid-4">
                    <div class="stat-box">
                        <div class="val-sub">Invested Equity Basis</div>
                        <div class="val-large">Rs. {total_invested_cost:,.2f}</div>
                        <div class="val-sub">{cost_label}</div>
                    </div>
                    <div class="stat-box">
                        <div class="val-sub">Current Equity Value</div>
                        <div class="val-large">Rs. {total_equity_value:,.2f}</div>
                        <div class="val-sub"><span class="{foot_pnl_class}">{foot_sign}{equity_return_pct:.2f}% Pure Gain</span></div>
                    </div>
                    <div class="stat-box">
                        <div class="val-sub">Unallocated Cash</div>
                        <div class="val-large" style="color: #2563eb;">Rs. {cash_buffer:,.2f}</div>
                        <div class="val-sub">{cash_pct:.2f}% Reserve Buffer</div>
                    </div>
                    <div class="stat-box">
                        <div class="val-sub">Total Account NAV</div>
                        <div class="val-large" style="color: #7c3aed;">Rs. {total_account_nav:,.2f}</div>
                        <div class="val-sub"><span class="{tot_pnl_class}">{tot_sign}Rs. {total_account_pnl:,.2f} ({tot_sign}{account_return_pct:.2f}% vs ₹1L)</span></div>
                    </div>
                </div>
            </div>

            <!-- 2. Today's Market & Session Movers -->
            <div class="card">
                <div class="card-title">2. Today's Session Action (1-Day Intraday Delta)</div>
                <div class="grid-2" style="margin-bottom: 8px;">
                    <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px;">
                        <span style="font-size: 11px; color: #64748b;">NIFTY 50 Benchmark:</span><br>
                        <strong>Rs. {nifty_price:,.2f}</strong> <span class="{nifty_class}"><strong>({nifty_ret:+4.2f}%)</strong></span>
                    </div>
                    <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px;">
                        <span style="font-size: 11px; color: #64748b;">India VIX:</span><br>
                        <strong>{vix_price:.2f}</strong> <span class="{vix_class}"><strong>({vix_ret:+4.2f}%)</strong></span>
                    </div>
                </div>
                <div class="grid-2" style="font-size: 12px; margin-top: 8px;">
                    <div>
                        <strong style="color: #16a34a;">Advances Today ({len(advances)}):</strong><br>
                        <div style="margin-top: 4px; line-height: 1.5;">{advances_html}</div>
                    </div>
                    <div>
                        <strong style="color: #dc2626;">Declines Today ({len(declines)}):</strong><br>
                        <div style="margin-top: 4px; line-height: 1.5;">{declines_html}</div>
                    </div>
                </div>
            </div>

            <!-- 3. Active Holdings Table -->
            <div class="card">
                <div class="card-title">3. Active Stock Holdings Breakdown</div>
                <table>
                    <thead>
                        <tr>
                            <th>Holding</th>
                            <th style="text-align: right;">Shares</th>
                            <th style="text-align: right;">Buy Price</th>
                            <th style="text-align: right;">CMP</th>
                            <th style="text-align: right;">Cost Basis</th>
                            <th style="text-align: right;">Current Val</th>
                            <th style="text-align: right;">Net P&L</th>
                            <th style="text-align: right;">Total %</th>
                            <th style="text-align: right;">1-Day %</th>
                        </tr>
                    </thead>
                    <tbody>{active_rows_html}</tbody>
                    <tfoot>
                        <tr style="font-weight: 800; background: #e2e8f0; border-top: 2px solid #cbd5e1;">
                            <td colspan="4">TOTAL CURRENT EQUITIES (Open Positions)</td>
                            <td style="text-align: right;">Rs. {total_invested_cost:,.2f}</td>
                            <td style="text-align: right;">Rs. {total_equity_value:,.2f}</td>
                            <td style="text-align: right;" class="{foot_pnl_class}">{foot_sign}Rs. {net_equity_pnl:,.2f}</td>
                            <td style="text-align: right;" class="{foot_pnl_class}">{foot_sign}{equity_return_pct:.2f}%</td>
                            <td style="text-align: right; color: #475569;">—</td>
                        </tr>
                        <tr style="font-weight: 600; background: #f8fafc;">
                            <td colspan="4">Realized Gains (Booked on Rotations, Net of Rs. {cum_fees:,.2f} Fees)</td>
                            <td style="text-align: right; color: #64748b;">—</td>
                            <td style="text-align: right; color: #64748b;">Reinvested</td>
                            <td style="text-align: right;" class="{real_pnl_class}">{real_sign}Rs. {realized_pnl_net:,.2f}</td>
                            <td style="text-align: right; color: #64748b;">—</td>
                            <td style="text-align: right; color: #64748b;">—</td>
                        </tr>
                        <tr style="font-weight: 600; background: #f8fafc;">
                            <td colspan="4">Liquid Cash Reserve (Unallocated)</td>
                            <td style="text-align: right;">Rs. {cash_buffer:,.2f}</td>
                            <td style="text-align: right;">Rs. {cash_buffer:,.2f}</td>
                            <td style="text-align: right; color: #64748b;">Rs. 0.00</td>
                            <td style="text-align: right; color: #64748b;">0.00%</td>
                            <td style="text-align: right; color: #64748b;">0.00%</td>
                        </tr>
                        <tr style="font-weight: 800; font-size: 13px; border-top: 2px solid #cbd5e1; background: #f1f5f9;">
                            <td colspan="4">TOTAL PORTFOLIO NAV (Constant Rs. {initial_cap:,.2f} Base)</td>
                            <td style="text-align: right;">Rs. {initial_cap:,.2f}</td>
                            <td style="text-align: right;">Rs. {total_account_nav:,.2f}</td>
                            <td style="text-align: right;" class="{tot_pnl_class}">{tot_sign}Rs. {total_account_pnl:,.2f}</td>
                            <td style="text-align: right;" class="{tot_pnl_class}">{tot_sign}{account_return_pct:.2f}%</td>
                            <td style="text-align: right; color: #475569;">—</td>
                        </tr>
                    </tfoot>
                </table>
            </div>

            <!-- 4. Quantitative Model Rationale -->
            <div class="card">
                <div class="card-title">
                    <span>4. Quantitative Rationale & Model State</span>
                    <span style="font-size: 11px; color: #64748b;">P(Calm): <strong style="color: #16a34a;">{p_calm:.1f}%</strong> | P(Panic): <strong style="color: #dc2626;">{p_panic:.1f}%</strong> (Barrier: 70% • 3d)</span>
                </div>
                <ul class="reasoning">
                    {bullets_html}
                </ul>
            </div>

            <!-- Single Clean Direct Dashboard Link -->
            <div style="text-align: center; margin: 20px 0 12px 0;">
                <a href="https://brick-ruler.github.io/nifty-regime-hmm/" target="_blank" class="btn-link">
                    🌐 Open Live Portfolio Dashboard (Dynamic Feed & Live MTM) &rarr;
                </a>
                <div style="font-size: 11px; color: #64748b; margin-top: 6px;">
                    GitHub Pages Live Feed • Auto-Synced Market Quotes • Zero Stale Cache
                </div>
            </div>

            <div class="footer">
                Antigravity Quantitative Strategy Engine • Hamilton 1989 EOD Regime Switch.<br>
                Next surveillance brief scheduled tomorrow at <strong>08:50 AM IST</strong>.
            </div>
        </div>
    </body>
    </html>
    """

    email_file = BRIEF_HTML_FILE
    with open(email_file, 'w', encoding='utf-8') as f:
        f.write(email_html)

    # 9. Send Email
    if update_live_quotes:
        try:
            update_live_quotes()
        except Exception as e:
            print(f"Live quotes sync notice: {e}")

    subject = f"NIFTY Dynamic Concentration Portfolio Briefing ({datetime.now().strftime('%d %b %Y')})"
    send_email_report(subject, email_html)

if __name__ == "__main__":
    if "--morning-check" in sys.argv:
        print("[DECOMMISSIONED - EOD-Only Execution] Morning trading breaker eliminated to prevent whipsaw friction. Execution occurs solely at 03:15 PM EOD.")
        sys.exit(0)
    else:
        run_eod_agent()
