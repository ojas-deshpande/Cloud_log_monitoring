"""
app.py — Cloud Log Monitoring & Alert System
=============================================
Single-file Flask application.

Features:
  - AWS CloudWatch log ingestion (or local mock for testing)
  - Searchable log dashboard with Bootstrap
  - ERROR / CRITICAL / 4xx / 5xx keyword analysis
  - Background thread alert engine (>5 errors in 60s)
  - Chart.js bar chart — Errors vs. Time

Environment Variables (all optional — app uses mock data if absent):
  AWS_ACCESS_KEY_ID       Your AWS access key
  AWS_SECRET_ACCESS_KEY   Your AWS secret key
  AWS_REGION              AWS region (default: us-east-1)
  LOG_GROUP_NAME          CloudWatch log group to monitor
  LOG_STREAM_NAME         CloudWatch log stream (optional)
  ALERT_EMAIL             Dummy SMTP recipient address
  FLASK_PORT              Port to run the server on (default: 5000)
  FLASK_SECRET_KEY        Flask secret key
  USE_MOCK                Set to "true" to force mock data even if AWS is configured

Usage:
  pip install flask boto3 python-dotenv
  python app.py
"""

import os
import re
import time
import smtplib
import logging
import threading
import random
from datetime import datetime, timedelta, timezone
from collections import defaultdict, deque
from email.mime.text import MIMEText

from flask import Flask, jsonify, render_template_string, request
from dotenv import load_dotenv

# ── Load environment variables from .env if present ──────────────────────────
load_dotenv()

# ── Logging setup ─────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("CloudLogMonitor")

# ── Configuration ─────────────────────────────────────────────────────────────
AWS_ACCESS_KEY_ID     = os.getenv("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
AWS_REGION            = os.getenv("AWS_REGION", "us-east-1")
LOG_GROUP_NAME        = os.getenv("LOG_GROUP_NAME", "/aws/lambda/my-function")
LOG_STREAM_NAME       = os.getenv("LOG_STREAM_NAME", "")
ALERT_EMAIL           = os.getenv("ALERT_EMAIL", "admin@example.com")
FLASK_PORT            = int(os.getenv("FLASK_PORT", 5000))
FLASK_SECRET_KEY      = os.getenv("FLASK_SECRET_KEY", "dev-secret-cloudwatch-monitor")
USE_MOCK              = os.getenv("USE_MOCK", "").lower() in ("true", "1", "yes")

# Alert thresholds
ALERT_THRESHOLD       = 5    # number of errors
ALERT_WINDOW_SECONDS  = 60   # within this many seconds

# ── Global state ──────────────────────────────────────────────────────────────
_log_store   = deque(maxlen=500)   # rolling buffer of ingested log entries
_alert_log   = deque(maxlen=50)    # recent alerts triggered
_error_times = deque()             # timestamps of recent errors for rate detection
_seen_error_event_ids = set()       # prevent re-counting already fetched events
_seen_error_event_order = deque()
_last_alert_at = 0.0
_lock        = threading.Lock()    # thread safety for shared state

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1: MOCK LOG GENERATOR
# Used when AWS credentials are absent or USE_MOCK=true
# ─────────────────────────────────────────────────────────────────────────────

_MOCK_MESSAGES = [
    "INFO  Request received: GET /api/users",
    "INFO  Database query executed in 12ms",
    "INFO  Cache hit ratio: 94.3%",
    "INFO  User login successful: user_id=1042",
    "ERROR Failed to connect to database: timeout after 30s",
    "ERROR NullPointerException in UserService.getProfile() line 142",
    "CRITICAL Disk usage at 98% — immediate action required",
    "ERROR HTTP 500 Internal Server Error on POST /api/checkout",
    "INFO  Scheduled job 'send_digest' completed in 340ms",
    "CRITICAL Memory limit exceeded — OOMKiller activated",
    "ERROR HTTP 404 Not Found: /api/v1/legacy-endpoint",
    "INFO  S3 upload successful: report_2024.pdf",
    "ERROR Authentication failed: invalid JWT token",
    "INFO  Health check passed",
    "ERROR HTTP 500 Unhandled exception in payment gateway",
    "INFO  Backup completed: 2.3 GB uploaded",
    "CRITICAL SSL certificate expires in 2 days",
    "ERROR HTTP 403 Forbidden: insufficient permissions for user_id=99",
    "INFO  Auto-scaling triggered: +2 instances",
    "ERROR Rate limit exceeded for API key ending in ...4f8a",
]


def generate_mock_logs(count: int = 30) -> list[dict]:
    """Generate fake log entries that look like CloudWatch output."""
    logs = []
    now  = datetime.now(timezone.utc)
    for i in range(count):
        offset     = random.randint(0, 300)           # within last 5 minutes
        timestamp  = now - timedelta(seconds=offset)
        message    = random.choice(_MOCK_MESSAGES)
        logs.append({
            "event_id":   f"mock-{timestamp.isoformat()}-{i}",
            "timestamp":  timestamp.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "message":    message,
            "source":     "mock-stream",
            "ingested_at": now.isoformat(),
        })
    # Sort newest first
    logs.sort(key=lambda x: x["timestamp"], reverse=True)
    return logs


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2: AWS CLOUDWATCH LOG INGESTION
# ─────────────────────────────────────────────────────────────────────────────

def _get_boto3_client():
    """
    Create and return a boto3 CloudWatch Logs client.
    Returns None if boto3 is unavailable or credentials are missing.
    """
    if not AWS_ACCESS_KEY_ID or not AWS_SECRET_ACCESS_KEY:
        return None
    try:
        import boto3
        client = boto3.client(
            "logs",
            aws_access_key_id=AWS_ACCESS_KEY_ID,
            aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
            region_name=AWS_REGION,
        )
        return client
    except Exception as e:
        logger.warning(f"boto3 client creation failed: {e}")
        return None


def fetch_cloudwatch_logs(limit: int = 50) -> list[dict]:
    """
    Fetch the latest log events from AWS CloudWatch.

    Queries the configured LOG_GROUP_NAME for the most recent `limit` events.
    Returns a list of dicts compatible with the rest of the system.
    Falls back to mock data if AWS is unavailable.
    """
    if USE_MOCK:
        logger.info("USE_MOCK=true — returning mock logs")
        return generate_mock_logs(limit)

    client = _get_boto3_client()
    if client is None:
        logger.info("No AWS credentials found — returning mock logs")
        return generate_mock_logs(limit)

    try:
        kwargs = {
            "logGroupName":  LOG_GROUP_NAME,
            "limit":         limit,
            "startFromHead": False,     # start from newest
        }
        if LOG_STREAM_NAME:
            kwargs["logStreamName"] = LOG_STREAM_NAME

        response = client.filter_log_events(**kwargs)
        events   = response.get("events", [])

        logs = []
        for event in events:
            # CloudWatch gives timestamps in milliseconds since epoch
            ts_ms = event.get("timestamp", 0)
            ts    = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            message = event.get("message", "").strip()
            source = event.get("logStreamName", LOG_GROUP_NAME)
            logs.append({
                "event_id":    event.get("eventId") or f"{source}:{ts_ms}:{message[:200]}",
                "timestamp":   ts.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "message":     message,
                "source":      source,
                "ingested_at": datetime.now(timezone.utc).isoformat(),
            })

        logger.info(f"Fetched {len(logs)} events from CloudWatch: {LOG_GROUP_NAME}")
        return logs

    except Exception as e:
        logger.error(f"CloudWatch fetch failed: {e} — falling back to mock data")
        return generate_mock_logs(limit)


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3: ERROR ANALYSIS
# ─────────────────────────────────────────────────────────────────────────────

# Patterns we classify as errors/warnings
_ERROR_PATTERNS = re.compile(
    r"\b(ERROR|CRITICAL|FATAL|EXCEPTION|TRACEBACK)\b"
    r"|HTTP\s+(4\d{2}|5\d{2})"
    r"|\b(500|404|403|401|429)\b",
    re.IGNORECASE,
)
_WARNING_PATTERNS = re.compile(r"\b(WARN|WARNING)\b", re.IGNORECASE)


def classify_log(message: str) -> str:
    """
    Return 'error', 'warning', or 'info' based on message content.
    """
    if _ERROR_PATTERNS.search(message):
        return "error"
    if _WARNING_PATTERNS.search(message):
        return "warning"
    return "info"


def analyze_logs(logs: list[dict]) -> dict:
    """
    Parse a list of log dicts and return summary statistics.

    Returns:
        {
          "total":    int,
          "errors":   int,
          "warnings": int,
          "infos":    int,
          "chart_data": { "labels": [...], "counts": [...] }
        }
    """
    counts = {"error": 0, "warning": 0, "info": 0}
    # Bucket errors by minute for the chart
    error_by_minute: dict[str, int] = defaultdict(int)

    for log in logs:
        level = classify_log(log["message"])
        counts[level] += 1
        log["level"] = level   # annotate in-place

        if level == "error":
            # Extract "YYYY-MM-DD HH:MM" as the minute bucket key
            minute_key = log["timestamp"][:16]
            error_by_minute[minute_key] += 1

    # Sort by time for the chart
    sorted_minutes = sorted(error_by_minute.keys())

    return {
        "total":    len(logs),
        "errors":   counts["error"],
        "warnings": counts["warning"],
        "infos":    counts["info"],
        "chart_data": {
            "labels": sorted_minutes,
            "counts": [error_by_minute[m] for m in sorted_minutes],
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4: ALERTING
# ─────────────────────────────────────────────────────────────────────────────

def _send_dummy_email_alert(error_count: int, window_seconds: int):
    """
    Simulate sending an SMTP email alert.
    In production replace with real SMTP credentials.
    """
    subject = f"🚨 ALERT: {error_count} errors in {window_seconds}s"
    body    = (
        f"Cloud Log Monitor triggered an alert.\n\n"
        f"  Errors detected : {error_count}\n"
        f"  Time window     : {window_seconds} seconds\n"
        f"  Threshold       : {ALERT_THRESHOLD}\n"
        f"  Time            : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"Please check your CloudWatch log group: {LOG_GROUP_NAME}"
    )

    # Log the simulated email (replace with real smtplib code in production)
    logger.critical("=" * 60)
    logger.critical(f"  EMAIL ALERT TRIGGERED → {ALERT_EMAIL}")
    logger.critical(f"  Subject : {subject}")
    logger.critical(f"  Body    : {body}")
    logger.critical("=" * 60)

    # --- Uncomment for real SMTP ---
    # msg = MIMEText(body)
    # msg["Subject"] = subject
    # msg["From"]    = "monitor@yourapp.com"
    # msg["To"]      = ALERT_EMAIL
    # with smtplib.SMTP("smtp.gmail.com", 587) as server:
    #     server.starttls()
    #     server.login("you@gmail.com", "app-password")
    #     server.send_message(msg)

    return {"subject": subject, "body": body, "to": ALERT_EMAIL}


def _remember_error_event(log: dict, observed_at: float) -> bool:
    """
    Return True only when this error event has not been counted before.
    CloudWatch polling can return overlapping batches, so alert rates should
    count unique events instead of every fetch cycle.
    """
    event_id = log.get("event_id") or f"{log.get('timestamp')}|{log.get('source')}|{log.get('message')}"
    if event_id in _seen_error_event_ids:
        return False

    _seen_error_event_ids.add(event_id)
    _seen_error_event_order.append(event_id)
    while len(_seen_error_event_order) > 1000:
        old_event_id = _seen_error_event_order.popleft()
        _seen_error_event_ids.discard(old_event_id)

    _error_times.append(observed_at)
    return True


def _alert_engine():
    """
    Background thread: polls every 10 seconds.
    If more than ALERT_THRESHOLD errors occurred within ALERT_WINDOW_SECONDS, alert.
    """
    logger.info(f"Alert engine started (threshold={ALERT_THRESHOLD} errors / {ALERT_WINDOW_SECONDS}s)")
    global _last_alert_at

    while True:
        time.sleep(10)
        try:
            now    = time.time()
            cutoff = now - ALERT_WINDOW_SECONDS

            with _lock:
                # Remove timestamps outside the window
                while _error_times and _error_times[0] < cutoff:
                    _error_times.popleft()
                recent_count = len(_error_times)
                should_alert = (
                    recent_count > ALERT_THRESHOLD
                    and now - _last_alert_at >= ALERT_WINDOW_SECONDS
                )
                if should_alert:
                    _last_alert_at = now

            if should_alert:
                alert_detail = _send_dummy_email_alert(recent_count, ALERT_WINDOW_SECONDS)
                with _lock:
                    _alert_log.appendleft({
                        "time":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "count":   recent_count,
                        "subject": alert_detail["subject"],
                    })
        except Exception as e:
            logger.error(f"Alert engine error: {e}")


def _ingest_loop():
    """
    Background thread: fetches fresh logs every 30 seconds and stores them.
    Also records error timestamps for the alert engine.
    """
    logger.info("Log ingest loop started (interval=30s)")
    while True:
        try:
            fresh_logs = fetch_cloudwatch_logs(limit=50)
            analyzed   = analyze_logs(fresh_logs)

            with _lock:
                _log_store.clear()
                for log in fresh_logs:
                    _log_store.appendleft(log)

                # Record error timestamps for alert engine
                now = time.time()
                for log in fresh_logs:
                    if log.get("level") == "error":
                        _remember_error_event(log, now)

            logger.info(
                f"Ingested {analyzed['total']} logs | "
                f"errors={analyzed['errors']} warnings={analyzed['warnings']}"
            )
        except Exception as e:
            logger.error(f"Ingest loop error: {e}")

        time.sleep(30)


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5: HTML DASHBOARD TEMPLATE
# ─────────────────────────────────────────────────────────────────────────────

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cloud Log Monitor</title>

<!-- Bootstrap 5 -->
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
<!-- Google Fonts -->
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Syne:wght@700;800&display=swap" rel="stylesheet">
<!-- Chart.js -->
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js"></script>

<style>
  :root {
    --bg:        #0b0f1a;
    --surface:   #111827;
    --surface2:  #1a2235;
    --border:    #1e2d45;
    --accent:    #00d4ff;
    --accent2:   #ff4f6d;
    --accent3:   #f59e0b;
    --text:      #e2e8f0;
    --muted:     #64748b;
    --success:   #10b981;
    --mono:      'JetBrains Mono', monospace;
    --head:      'Syne', sans-serif;
  }

  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    background: var(--bg);
    color: var(--text);
    font-family: var(--mono);
    font-size: 13px;
    min-height: 100vh;
  }

  /* ── Scanline overlay ── */
  body::before {
    content: '';
    position: fixed; inset: 0;
    background: repeating-linear-gradient(
      0deg,
      transparent,
      transparent 2px,
      rgba(0,0,0,.07) 2px,
      rgba(0,0,0,.07) 4px
    );
    pointer-events: none;
    z-index: 999;
  }

  /* ── Topbar ── */
  .topbar {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 14px 28px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    position: sticky; top: 0; z-index: 100;
  }
  .topbar-brand {
    font-family: var(--head);
    font-size: 20px;
    font-weight: 800;
    letter-spacing: -0.5px;
    color: var(--accent);
    text-shadow: 0 0 20px rgba(0,212,255,.4);
    display: flex; align-items: center; gap: 10px;
  }
  .topbar-brand span { color: var(--text); }
  .status-dot {
    width: 9px; height: 9px;
    border-radius: 50%;
    background: var(--success);
    box-shadow: 0 0 8px var(--success);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50%       { opacity: .4; }
  }
  .last-refresh { color: var(--muted); font-size: 11px; }

  /* ── Layout ── */
  .main-wrap { padding: 24px 28px; max-width: 1600px; margin: 0 auto; }

  /* ── Stat cards ── */
  .stat-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 14px;
    margin-bottom: 24px;
  }
  @media (max-width: 900px) { .stat-grid { grid-template-columns: repeat(2,1fr); } }

  .stat-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px 20px;
    position: relative;
    overflow: hidden;
    transition: border-color .2s;
  }
  .stat-card:hover { border-color: var(--accent); }
  .stat-card::after {
    content: '';
    position: absolute; top: 0; left: 0;
    width: 3px; height: 100%;
  }
  .stat-card.total::after  { background: var(--accent); }
  .stat-card.errors::after { background: var(--accent2); }
  .stat-card.warns::after  { background: var(--accent3); }
  .stat-card.info::after   { background: var(--success); }

  .stat-label {
    font-size: 10px; text-transform: uppercase;
    letter-spacing: 1.5px; color: var(--muted); margin-bottom: 8px;
  }
  .stat-value {
    font-family: var(--head);
    font-size: 36px; font-weight: 800; line-height: 1;
  }
  .stat-card.total  .stat-value { color: var(--accent); }
  .stat-card.errors .stat-value { color: var(--accent2); }
  .stat-card.warns  .stat-value { color: var(--accent3); }
  .stat-card.info   .stat-value { color: var(--success); }

  /* ── Panel ── */
  .panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    margin-bottom: 20px;
  }
  .panel-header {
    padding: 14px 18px;
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center;
    justify-content: space-between; gap: 12px;
  }
  .panel-title {
    font-family: var(--head);
    font-size: 13px; font-weight: 700;
    text-transform: uppercase; letter-spacing: 1px;
    color: var(--accent);
  }
  .panel-body { padding: 18px; }

  /* ── Chart ── */
  .chart-wrap { position: relative; height: 200px; }

  /* ── Search ── */
  .search-input {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
    font-family: var(--mono);
    font-size: 12px;
    padding: 7px 12px;
    width: 280px;
    outline: none;
    transition: border-color .2s;
  }
  .search-input::placeholder { color: var(--muted); }
  .search-input:focus { border-color: var(--accent); }

  /* ── Log table ── */
  .log-table-wrap { overflow-x: auto; }
  table.log-table {
    width: 100%; border-collapse: collapse; font-size: 12px;
  }
  .log-table th {
    background: var(--surface2);
    color: var(--muted);
    font-size: 10px; text-transform: uppercase; letter-spacing: 1px;
    padding: 9px 14px; text-align: left;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }
  .log-table td {
    padding: 8px 14px;
    border-bottom: 1px solid rgba(30,45,69,.5);
    vertical-align: top;
    line-height: 1.6;
  }
  .log-table tr:hover td { background: rgba(0,212,255,.03); }

  /* level badges */
  .badge-level {
    display: inline-block;
    padding: 2px 8px; border-radius: 4px;
    font-size: 10px; font-weight: 600; letter-spacing: .5px;
    text-transform: uppercase; white-space: nowrap;
  }
  .badge-error    { background: rgba(255,79,109,.15); color: var(--accent2); border: 1px solid rgba(255,79,109,.3); }
  .badge-warning  { background: rgba(245,158,11,.15); color: var(--accent3); border: 1px solid rgba(245,158,11,.3); }
  .badge-info     { background: rgba(16,185,129,.1);  color: var(--success); border: 1px solid rgba(16,185,129,.25); }

  /* Highlight matched keywords */
  .kw-error    { color: var(--accent2); font-weight: 600; }
  .kw-warning  { color: var(--accent3); font-weight: 600; }
  .kw-http     { color: var(--accent);  font-weight: 600; }

  /* ── Alerts panel ── */
  .alert-item {
    background: rgba(255,79,109,.07);
    border: 1px solid rgba(255,79,109,.2);
    border-radius: 6px;
    padding: 10px 14px;
    margin-bottom: 8px;
    font-size: 12px;
  }
  .alert-item strong { color: var(--accent2); }
  .no-alerts { color: var(--muted); font-size: 12px; }

  /* ── Refresh button ── */
  .btn-refresh {
    background: transparent;
    border: 1px solid var(--accent);
    color: var(--accent);
    border-radius: 6px;
    padding: 6px 14px;
    font-family: var(--mono);
    font-size: 11px;
    cursor: pointer;
    transition: background .2s, color .2s;
  }
  .btn-refresh:hover { background: var(--accent); color: var(--bg); }

  /* ── Source tag ── */
  .source-tag {
    color: var(--muted); font-size: 11px;
    white-space: nowrap; overflow: hidden;
    text-overflow: ellipsis; max-width: 160px;
  }

  /* ── Two-column grid ── */
  .two-col { display: grid; grid-template-columns: 2fr 1fr; gap: 20px; }
  @media (max-width: 1100px) { .two-col { grid-template-columns: 1fr; } }

  /* loading spinner */
  #loading-overlay {
    position: fixed; inset: 0;
    background: var(--bg);
    display: flex; align-items: center; justify-content: center;
    z-index: 500; transition: opacity .4s;
  }
  .spinner {
    width: 40px; height: 40px;
    border: 3px solid var(--border);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin .7s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>

<!-- Loading overlay -->
<div id="loading-overlay"><div class="spinner"></div></div>

<!-- Topbar -->
<div class="topbar">
  <div class="topbar-brand">
    <div class="status-dot"></div>
    Cloud<span>Log</span> Monitor
  </div>
  <div style="display:flex;align-items:center;gap:16px;">
    <span class="last-refresh">Last refresh: <span id="last-refresh-time">—</span></span>
    <button class="btn-refresh" onclick="loadData()">↺ Refresh</button>
  </div>
</div>

<!-- Main -->
<div class="main-wrap">

  <!-- Stat Cards -->
  <div class="stat-grid">
    <div class="stat-card total">
      <div class="stat-label">Total Logs</div>
      <div class="stat-value" id="stat-total">—</div>
    </div>
    <div class="stat-card errors">
      <div class="stat-label">Errors</div>
      <div class="stat-value" id="stat-errors">—</div>
    </div>
    <div class="stat-card warns">
      <div class="stat-label">Warnings</div>
      <div class="stat-value" id="stat-warnings">—</div>
    </div>
    <div class="stat-card info">
      <div class="stat-label">Info</div>
      <div class="stat-value" id="stat-info">—</div>
    </div>
  </div>

  <!-- Two-column layout: Chart + Alerts -->
  <div class="two-col" style="margin-bottom:20px;">

    <!-- Chart -->
    <div class="panel">
      <div class="panel-header">
        <div class="panel-title">Errors vs. Time</div>
        <span style="color:var(--muted);font-size:11px;">bar chart — last ingestion</span>
      </div>
      <div class="panel-body">
        <div class="chart-wrap">
          <canvas id="errorChart"></canvas>
        </div>
      </div>
    </div>

    <!-- Alerts -->
    <div class="panel">
      <div class="panel-header">
        <div class="panel-title">🚨 Alerts</div>
        <span style="color:var(--muted);font-size:11px;">threshold: {{ threshold }} errors / {{ window }}s</span>
      </div>
      <div class="panel-body" id="alerts-body">
        <span class="no-alerts">No alerts triggered yet.</span>
      </div>
    </div>

  </div>

  <!-- Log Table -->
  <div class="panel">
    <div class="panel-header">
      <div class="panel-title">Log Stream</div>
      <input class="search-input" type="text" id="search-input"
             placeholder="Search logs..." oninput="filterTable()">
    </div>
    <div class="panel-body" style="padding:0;">
      <div class="log-table-wrap">
        <table class="log-table" id="log-table">
          <thead>
            <tr>
              <th>Timestamp</th>
              <th>Level</th>
              <th>Message</th>
              <th>Source</th>
            </tr>
          </thead>
          <tbody id="log-tbody">
            <tr><td colspan="4" style="color:var(--muted);padding:20px;">Loading logs…</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>

</div><!-- /main-wrap -->

<script>
// ── Chart instance ──────────────────────────────────────────────────────────
let errorChart = null;

function initChart(labels, data) {
  const ctx = document.getElementById('errorChart').getContext('2d');
  if (errorChart) errorChart.destroy();

  errorChart = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: labels,
      datasets: [{
        label: 'Errors',
        data: data,
        backgroundColor: 'rgba(255,79,109,0.6)',
        borderColor:     'rgba(255,79,109,1)',
        borderWidth:     1,
        borderRadius:    4,
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#111827',
          borderColor:     '#1e2d45',
          borderWidth:     1,
          titleColor:      '#e2e8f0',
          bodyColor:       '#64748b',
        }
      },
      scales: {
        x: {
          ticks: { color: '#64748b', font: { family: 'JetBrains Mono', size: 10 }, maxRotation: 45 },
          grid:  { color: 'rgba(30,45,69,0.6)' },
        },
        y: {
          ticks: { color: '#64748b', font: { family: 'JetBrains Mono', size: 10 }, stepSize: 1 },
          grid:  { color: 'rgba(30,45,69,0.6)' },
          beginAtZero: true,
        }
      }
    }
  });
}

// ── Escape and highlight log messages ──────────────────────────────────────
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  }[ch]));
}

function highlightMessage(msg) {
  return escapeHtml(msg)
    .replace(/\\b(ERROR|CRITICAL|FATAL|EXCEPTION)\\b/g,  '<span class="kw-error">$1</span>')
    .replace(/\\b(WARN|WARNING)\\b/g,                     '<span class="kw-warning">$1</span>')
    .replace(/\\b(HTTP\\s+)?(4\\d{2}|5\\d{2})\\b/g,       '<span class="kw-http">$&</span>');
}

function levelBadge(level) {
  if (level === 'error')   return '<span class="badge-level badge-error">error</span>';
  if (level === 'warning') return '<span class="badge-level badge-warning">warn</span>';
  return '<span class="badge-level badge-info">info</span>';
}

// ── Render log table rows ───────────────────────────────────────────────────
let _allLogs = [];

function renderTable(logs) {
  const tbody = document.getElementById('log-tbody');
  if (!logs.length) {
    tbody.innerHTML = '<tr><td colspan="4" style="color:var(--muted);padding:20px;">No logs found.</td></tr>';
    return;
  }
  tbody.innerHTML = logs.map(log => {
    const message = String(log.message ?? '');
    return `
    <tr data-msg="${escapeHtml(message.toLowerCase())}">
      <td style="white-space:nowrap;color:var(--muted)">${escapeHtml(log.timestamp)}</td>
      <td>${levelBadge(log.level)}</td>
      <td>${highlightMessage(message)}</td>
      <td><div class="source-tag">${escapeHtml(log.source)}</div></td>
    </tr>
  `}).join('');
}

function filterTable() {
  const q = document.getElementById('search-input').value.toLowerCase();
  if (!q) { renderTable(_allLogs); return; }
  renderTable(_allLogs.filter(l => String(l.message ?? '').toLowerCase().includes(q)));
}

// ── Render alerts ───────────────────────────────────────────────────────────
function renderAlerts(alerts) {
  const el = document.getElementById('alerts-body');
  if (!alerts.length) {
    el.innerHTML = '<span class="no-alerts">No alerts triggered yet.</span>';
    return;
  }
  el.innerHTML = alerts.map(a => `
    <div class="alert-item">
      <strong>⚡ ${escapeHtml(a.count)} errors detected</strong><br>
      <span style="color:var(--muted)">${escapeHtml(a.time)}</span><br>
      <span style="color:var(--muted);font-size:11px;">${escapeHtml(a.subject)}</span>
    </div>
  `).join('');
}

// ── Main data loader ────────────────────────────────────────────────────────
async function loadData() {
  try {
    const [logsResp, alertsResp] = await Promise.all([
      fetch('/api/logs'),
      fetch('/api/alerts'),
    ]);
    const logsData   = await logsResp.json();
    const alertsData = await alertsResp.json();

    // Stats
    document.getElementById('stat-total').textContent    = logsData.stats.total;
    document.getElementById('stat-errors').textContent   = logsData.stats.errors;
    document.getElementById('stat-warnings').textContent = logsData.stats.warnings;
    document.getElementById('stat-info').textContent     = logsData.stats.infos;

    // Chart
    const cd = logsData.stats.chart_data;
    initChart(cd.labels.length ? cd.labels : ['No data'], cd.counts.length ? cd.counts : [0]);

    // Table
    _allLogs = logsData.logs;
    filterTable();

    // Alerts
    renderAlerts(alertsData.alerts);

    // Timestamp
    document.getElementById('last-refresh-time').textContent =
      new Date().toLocaleTimeString();

  } catch (err) {
    console.error('Failed to load data:', err);
  }
}

// ── Boot ────────────────────────────────────────────────────────────────────
window.addEventListener('load', async () => {
  await loadData();
  // Hide loading overlay
  const overlay = document.getElementById('loading-overlay');
  overlay.style.opacity = '0';
  setTimeout(() => overlay.style.display = 'none', 400);
  // Auto-refresh every 30 seconds
  setInterval(loadData, 30000);
});
</script>
</body>
</html>
"""

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 6: FLASK APPLICATION
# ─────────────────────────────────────────────────────────────────────────────

app = Flask(__name__)
app.secret_key = FLASK_SECRET_KEY


@app.route("/")
def dashboard():
    """Serve the main dashboard HTML page."""
    return render_template_string(
        DASHBOARD_HTML,
        threshold=ALERT_THRESHOLD,
        window=ALERT_WINDOW_SECONDS,
    )


def _parse_limit(default: int = 100, maximum: int = 500):
    raw_limit = request.args.get("limit", str(default))
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        return None, jsonify({"error": "limit must be an integer"}), 400

    if limit < 1 or limit > maximum:
        return None, jsonify({"error": f"limit must be between 1 and {maximum}"}), 400

    return limit, None, None


@app.route("/api/logs")
def api_logs():
    """
    GET /api/logs
    Returns current logs from the in-memory store (populated by ingest loop).
    Falls back to a fresh fetch if the store is empty.
    Query params:
      ?limit=N    — max rows to return (default 100)
      ?level=error — filter by level (error | warning | info)
    """
    limit, error_response, status_code = _parse_limit()
    if error_response:
        return error_response, status_code

    level_filter = request.args.get("level", "").lower()

    with _lock:
        logs = list(_log_store)

    # If the ingest loop hasn't run yet, do a fresh fetch
    if not logs:
        logs = fetch_cloudwatch_logs(limit=limit)
        analyze_logs(logs)  # annotates level in-place

    if level_filter in ("error", "warning", "info"):
        logs = [l for l in logs if l.get("level") == level_filter]

    logs = logs[:limit]
    stats = analyze_logs(list(logs))

    return jsonify({"logs": logs, "stats": stats})


@app.route("/api/alerts")
def api_alerts():
    """
    GET /api/alerts
    Returns the list of triggered alerts.
    """
    with _lock:
        alerts = list(_alert_log)
    return jsonify({"alerts": alerts, "threshold": ALERT_THRESHOLD, "window": ALERT_WINDOW_SECONDS})


@app.route("/api/trigger-backup", methods=["POST"])
def api_trigger_backup():
    """
    POST /api/trigger-backup
    Manually trigger a fresh log fetch + analysis cycle (for testing).
    """
    fresh = fetch_cloudwatch_logs(limit=50)
    analyze_logs(fresh)
    with _lock:
        _log_store.clear()
        for log in fresh:
            _log_store.appendleft(log)
    return jsonify({"status": "ok", "fetched": len(fresh)})


@app.route("/api/status")
def api_status():
    """GET /api/status — health check + config summary."""
    using_mock = USE_MOCK or not AWS_ACCESS_KEY_ID
    return jsonify({
        "status":          "running",
        "mode":            "mock" if using_mock else "cloudwatch",
        "log_group":       LOG_GROUP_NAME,
        "region":          AWS_REGION,
        "alert_threshold": ALERT_THRESHOLD,
        "alert_window_s":  ALERT_WINDOW_SECONDS,
        "logs_in_store":   len(_log_store),
        "alerts_fired":    len(_alert_log),
    })


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 7: STARTUP
# ─────────────────────────────────────────────────────────────────────────────

def _start_background_threads():
    """Launch ingest loop and alert engine as daemon threads."""
    ingest_thread = threading.Thread(target=_ingest_loop, daemon=True, name="IngestLoop")
    alert_thread  = threading.Thread(target=_alert_engine, daemon=True, name="AlertEngine")
    ingest_thread.start()
    alert_thread.start()
    logger.info("Background threads started: IngestLoop, AlertEngine")


if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("  Cloud Log Monitoring & Alert System")
    logger.info("=" * 60)
    using_mock = USE_MOCK or not AWS_ACCESS_KEY_ID
    logger.info(f"  Mode       : {'MOCK (no AWS credentials)' if using_mock else 'AWS CloudWatch'}")
    if not using_mock:
        logger.info(f"  Log Group  : {LOG_GROUP_NAME}")
        logger.info(f"  Region     : {AWS_REGION}")
    logger.info(f"  Alert rule : > {ALERT_THRESHOLD} errors in {ALERT_WINDOW_SECONDS}s")
    logger.info(f"  Port       : {FLASK_PORT}")
    logger.info("=" * 60)

    _start_background_threads()

    app.run(
        host="0.0.0.0",
        port=FLASK_PORT,
        debug=False,       # Keep False — debug mode spawns duplicate threads
        use_reloader=False,
    )
