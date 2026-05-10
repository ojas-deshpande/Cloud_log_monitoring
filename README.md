# Cloud Log Monitoring & Alert System

A single-file Python/Flask application that ingests AWS CloudWatch logs,
displays them on a live dashboard, and triggers alerts when error rates spike.

---

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure (optional — runs on mock data without AWS)
cp .env.example .env
# Edit .env if you want real CloudWatch data

# 3. Run
python app.py
```

Open **http://localhost:5000** in your browser.

---

## Tests

```bash
# Install test dependencies
pip install -r requirements-dev.txt

# Run the automated test suite
pytest
```

The tests cover log classification, API validation/filtering, CloudWatch fallback
behavior, alert event de-duplication, and manual refresh behavior.

---

## Features

| Feature | Details |
|---------|---------|
| Log Ingestion | AWS CloudWatch via boto3, or mock data |
| Dashboard | Bootstrap 5, auto-refreshes every 30s |
| Searchable Table | Live client-side keyword filter |
| Error Analysis | Classifies ERROR / CRITICAL / 4xx / 5xx |
| Alerting | Background thread: >5 errors in 60s → console alert |
| Chart | Chart.js bar chart — Errors vs. Time |
| REST API | `/api/logs`, `/api/alerts`, `/api/status` |

---

## API Endpoints

| Method | URL | Description |
|--------|-----|-------------|
| GET | `/` | Dashboard UI |
| GET | `/api/logs?limit=100&level=error` | Log data + stats |
| GET | `/api/alerts` | Triggered alerts |
| GET | `/api/status` | Health check |
| POST | `/api/trigger-backup` | Force a log refresh |

---

## AWS Setup (if using real CloudWatch)

1. Go to **IAM** → Create user → attach policy `CloudWatchReadOnlyAccess`
2. Generate Access Key → copy into `.env`
3. Set `LOG_GROUP_NAME` to your log group (e.g. `/aws/lambda/my-function`)
4. Set `USE_MOCK=false` (or remove the line)

---

## Testing Alert Engine

The alert engine checks every 10 seconds. To trigger a test alert quickly:
1. Set `USE_MOCK=true` in `.env` (generates lots of ERROR logs)
2. Run `python app.py`
3. Watch the terminal — alert fires when >5 errors in 60s window
4. The dashboard Alerts panel updates on the next refresh

---

## File Structure

```
cloud_log_monitor/
├── app.py            ← Complete application (single file)
├── requirements.txt
├── .env.example
└── README.md
```

All HTML/CSS/JS is embedded in `app.py` via `render_template_string`.
