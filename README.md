# Cloud Log Monitoring & Alert System

A lightweight, single-file Python/Flask application that ingests AWS CloudWatch logs, displays them on an interactive live dashboard, and triggers intelligent alerts when error rates spike. Perfect for monitoring application health and responding to issues in real-time.

---

## 🎯 Overview

This project provides an end-to-end solution for cloud log monitoring with these core capabilities:

- **Log Ingestion**: Fetches logs from AWS CloudWatch or generates realistic mock data for testing
- **Live Dashboard**: Beautiful, responsive web interface with auto-refreshing metrics and charts
- **Intelligent Alerting**: Background monitoring thread detects error spikes and triggers alerts
- **REST API**: Programmatic access to logs, alerts, and system status
- **Search & Filter**: Client-side keyword filtering across all ingested logs
- **Error Analysis**: Automatic classification of ERROR, CRITICAL, 4xx, and 5xx log events

---

## ⚡ Quick Start

### 1. Installation

```bash
# Clone the repository
git clone https://github.com/ojas-deshpande/Cloud_log_monitoring.git
cd Cloud_log_monitoring

# Install dependencies
pip install -r requirements.txt
```

### 2. Configuration (Optional)

The application runs **with mock data by default**. To connect to real AWS CloudWatch:

```bash
# Copy the example environment file
cp .env.example .env

# Edit .env with your AWS credentials and log group name
# Required variables:
#   AWS_ACCESS_KEY_ID=your_key
#   AWS_SECRET_ACCESS_KEY=your_secret
#   AWS_REGION=us-east-1
#   LOG_GROUP_NAME=/aws/lambda/my-function
#   USE_MOCK=false
```

### 3. Run the Application

```bash
python app.py
```

Open your browser to **http://localhost:5000** and you'll see:
- A dashboard with real-time log statistics
- A searchable log table with color-coded severity levels
- An alerts panel showing triggered events
- A chart visualizing error trends over time

---

## 📋 Features

### Dashboard Components

| Component | Purpose | Refresh Rate |
|-----------|---------|--------------|
| **Stats Panel** | Shows total logs, error count, warning count | 30 seconds |
| **Search Bar** | Live client-side keyword filtering | Instant |
| **Log Table** | Sortable, color-coded log entries | 30 seconds |
| **Chart** | Bar graph of error events over time | 30 seconds |
| **Alerts Panel** | Shows triggered spike alerts | 30 seconds |
| **Refresh Button** | Manual trigger to fetch latest logs | On-demand |

### Alert Engine

- **Monitors** error/critical log events in real-time via a background thread
- **Triggers** when >5 errors occur within a 60-second sliding window
- **De-duplicates** repeated events by ID to avoid alert spam
- **Console output** with timestamp and event count for debugging

### Log Classification

The system automatically classifies log severity:
- **ERROR**: Logs containing "ERROR" or HTTP 500 status codes
- **CRITICAL**: High-priority system failures
- **WARNING**: Logs with "WARN" prefix or HTTP 4xx status codes
- **INFO**: General informational messages

---

## 🔌 API Endpoints

All endpoints return JSON. The `/api/` endpoints are useful for programmatic access and integration with external systems.

### Dashboard UI
```
GET /
```
Renders the interactive HTML dashboard.

### Fetch Logs
```
GET /api/logs?limit=100&level=error
```
Returns log entries with filtering and statistics.

**Query Parameters:**
- `limit` (optional, default=50): Number of logs to return (1-500)
- `level` (optional): Filter by severity — one of: `error`, `warning`, `info`, `critical`

**Response:**
```json
{
  "logs": [
    {
      "timestamp": "2026-05-10T14:53:55Z",
      "level": "ERROR",
      "message": "Database connection failed",
      "event_id": "evt-12345"
    }
  ],
  "stats": {
    "total": 42,
    "errors": 8,
    "warnings": 5,
    "infos": 29
  }
}
```

### Fetch Alerts
```
GET /api/alerts
```
Returns a list of triggered spike alerts with timestamps and error counts.

**Response:**
```json
{
  "alerts": [
    {
      "triggered_at": "2026-05-10T15:00:00Z",
      "error_count": 6,
      "message": "High error rate detected: 6 errors in 60s"
    }
  ]
}
```

### Health Check
```
GET /api/status
```
Simple status endpoint to verify the application is running.

**Response:**
```json
{
  "status": "ok",
  "uptime_seconds": 3600
}
```

### Trigger Manual Refresh
```
POST /api/trigger-backup
```
Forces an immediate fetch of the latest logs from CloudWatch.

**Response:**
```json
{
  "status": "ok",
  "fetched": 42
}
```

---

## 🧪 Testing

The project includes comprehensive automated tests covering:
- Log classification accuracy
- API validation and error handling
- CloudWatch fallback behavior when AWS is unavailable
- Alert de-duplication logic
- Manual refresh functionality

### Run Tests

```bash
# Install test dependencies
pip install -r requirements-dev.txt

# Run the full test suite
pytest

# Run with verbose output
pytest -v

# Run a specific test
pytest tests/test_app.py::test_logs_endpoint_returns_json_format
```

### Test Coverage

Key test scenarios:
- ✓ API returns valid JSON format
- ✓ Limit parameter validation (min 1, max 500)
- ✓ Level-based filtering (error, warning, info, critical)
- ✓ Graceful fallback to mock data when AWS is unavailable
- ✓ Alert event de-duplication by event ID
- ✓ Manual refresh updates in-memory log store

---

## 🔐 AWS Setup (Real CloudWatch Integration)

To monitor real AWS CloudWatch logs instead of mock data:

### Step 1: Create IAM User
1. Log in to AWS Console → **IAM** dashboard
2. Click **Users** → **Create user**
3. Give it a name (e.g., `CloudLogMonitor`)
4. Click **Next**

### Step 2: Attach Permissions
1. Search for and select policy: **CloudWatchReadOnlyAccess**
2. Click **Attach policies**
3. Review and **Create user**

### Step 3: Generate Access Key
1. Select the new user → **Security credentials** tab
2. Click **Create access key**
3. Choose **Application running outside AWS**
4. Copy the **Access Key ID** and **Secret Access Key**

### Step 4: Configure `.env`
```bash
cp .env.example .env
```

Edit `.env`:
```env
AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE
AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
AWS_REGION=us-east-1
LOG_GROUP_NAME=/aws/lambda/my-function
USE_MOCK=false
```

### Step 5: Verify
Run `python app.py` and check that logs appear on the dashboard. If errors occur, check the terminal for AWS credential or permission issues.

---

## 🚨 Testing the Alert Engine

The alert engine checks every 10 seconds for spikes. Here's how to test it:

### With Mock Data (Quick Test)
```bash
# Ensure .env has USE_MOCK=true
python app.py
```

The application generates synthetic ERROR logs. Watch the terminal — an alert will trigger when the error threshold (>5 in 60 seconds) is exceeded. You'll see:
```
[ALERT] High error rate: 7 errors detected in 60s window
```

The dashboard's **Alerts** panel updates on the next refresh (every 30 seconds).

### With Real CloudWatch
1. Configure `.env` to point to a log group with recent errors
2. Run `python app.py`
3. The alert engine will monitor incoming CloudWatch events
4. Alerts appear in the dashboard and terminal when thresholds are met

---

## 📁 Project Structure

```
Cloud_log_monitoring/
├── app.py                    # Complete Flask application (single file)
│   ├── Log fetching (CloudWatch / mock)
│   ├── Alert detection engine
│   ├── REST API endpoints
│   └── HTML/CSS/JS dashboard (embedded as template strings)
├── requirements.txt          # Production dependencies
├── requirements-dev.txt      # Development & test dependencies
├── .env.example              # Template for environment configuration
├── tests/
│   └── test_app.py          # Comprehensive test suite
└── README.md                 # This file
```

### Key Design Decisions

1. **Single-file architecture**: All logic in `app.py` for simplicity and ease of deployment
2. **Embedded templates**: HTML/CSS/JS embedded as template strings — no separate static files needed
3. **In-memory storage**: Logs stored in memory for speed; consider Redis for production scale
4. **Background thread**: Alert engine runs in a daemon thread, non-blocking to the Flask app
5. **Mock data fallback**: Always works, even without AWS credentials — great for demo and testing

---

## 🔧 Configuration Reference

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `USE_MOCK` | `true` | Use mock data instead of CloudWatch |
| `AWS_ACCESS_KEY_ID` | (none) | AWS IAM access key |
| `AWS_SECRET_ACCESS_KEY` | (none) | AWS IAM secret key |
| `AWS_REGION` | `us-east-1` | AWS region for CloudWatch |
| `LOG_GROUP_NAME` | (none) | CloudWatch log group name |
| `ALERT_THRESHOLD` | `5` | Error count threshold for alerts |
| `ALERT_WINDOW` | `60` | Time window (seconds) for alert detection |
| `FLASK_ENV` | `development` | Flask environment mode |

---

## 📊 Dashboard Features

### Responsive Design
- Works on desktop, tablet, and mobile
- Dark mode optimized for reduced eye strain
- Monospace font for log readability

### Search & Filter
Type in the **Search Logs** box to instantly filter by:
- Log message content
- Error codes
- Application names
- Request IDs
- Any other keywords in the log text

### Real-time Updates
- Dashboard auto-refreshes every 30 seconds
- Click **Refresh Now** to fetch immediately
- Stats update live as logs arrive

### Visual Indicators
- 🔴 **ERROR** / **CRITICAL**: Red badges
- 🟡 **WARNING**: Yellow badges
- 🟢 **INFO**: Green badges
- Keyword highlighting for matched search terms

---

## 🚀 Production Deployment

### Considerations

1. **Persistent Storage**: Replace in-memory `_log_store` with a database (PostgreSQL, DynamoDB)
2. **Scalability**: Use a message queue (RabbitMQ, SQS) for log ingestion
3. **Caching**: Add Redis for session management and cache
4. **Monitoring**: Deploy with monitoring tools (CloudWatch Insights, New Relic)
5. **Security**: 
   - Use AWS Secrets Manager instead of `.env` files
   - Enable HTTPS
   - Add authentication/authorization
   - Rate limit API endpoints

### Example Production Checklist
- [ ] Set `FLASK_ENV=production`
- [ ] Use a production WSGI server (Gunicorn, uWSGI)
- [ ] Run behind a reverse proxy (Nginx, CloudFront)
- [ ] Enable database persistence
- [ ] Configure CI/CD pipeline
- [ ] Set up log rotation
- [ ] Add distributed tracing (X-Ray)

---

## 🛠️ Troubleshooting

### Logs not appearing

**Problem**: Dashboard shows no logs, or "No logs available"

**Solutions**:
1. Verify `USE_MOCK=true` in `.env` or confirm you're running on localhost
2. If using AWS, check that credentials are valid: `aws s3 ls --profile default`
3. Ensure `LOG_GROUP_NAME` exists in your AWS region
4. Check CloudWatch for permissions errors in AWS CloudTrail

### Alerts not triggering

**Problem**: Error threshold exceeded but no alert fires

**Solutions**:
1. Verify alert engine is running (check terminal for background thread messages)
2. Ensure error rate exceeds threshold (>5 errors in 60 seconds)
3. Check that `USE_MOCK=true` to generate test errors
4. Try `POST /api/trigger-backup` to force a refresh

### Port already in use

**Problem**: "Address already in use" error on port 5000

**Solutions**:
```bash
# Use a different port
python -c "import app; app.app.run(port=5001)"

# Or kill existing process on port 5000
lsof -ti:5000 | xargs kill -9
```

### AWS credential errors

**Problem**: "UnauthorizedOperation" or similar AWS errors

**Solutions**:
1. Double-check AWS credentials in `.env`
2. Verify IAM user has `CloudWatchReadOnlyAccess` policy attached
3. Confirm AWS region matches your log group location
4. Check that log group name is exact (e.g., `/aws/lambda/my-function`, not `my-function`)

---

## 📚 Architecture

### Request Flow

```
User Browser
    ↓
Flask Route (GET /)
    ↓
Jinja Template Render
    ↓
HTML + Embedded CSS/JS
    ↓
Client-side JavaScript
    ↓
AJAX → /api/logs, /api/alerts
    ↓
Flask API Endpoints
    ↓
Log Store (in-memory)
    ↓
JSON Response
    ↓
Dashboard Table/Chart Update
```

### Alert Detection Flow

```
Background Thread (runs every 10s)
    ↓
Fetch recent logs
    ↓
Extract ERROR/CRITICAL events
    ↓
Track by event ID (de-duplicate)
    ↓
Count errors in 60s window
    ↓
If count > 5:
    ├→ Create alert object
    ├→ Append to _alert_store
    ├→ Print to console
    └→ Dashboard displays on next refresh
```

---

## 🤝 Contributing

Contributions are welcome! Here are some ideas:

- Add database persistence (PostgreSQL, DynamoDB)
- Implement user authentication
- Add more log source integrations (CloudTrail, Application Insights)
- Improve alert logic (ML-based anomaly detection)
- Add Slack/email notifications
- Create Kubernetes deployment manifests
- Add dark/light theme toggle
- Implement log export (CSV, PDF)

---

## 📄 License

This project is open source and available under the MIT License.

---

## 🙋 Support

For questions, issues, or feature requests:

1. Check the [Troubleshooting](#-troubleshooting) section above
2. Review test cases in `tests/test_app.py` for usage examples
3. Open a GitHub issue with:
   - Steps to reproduce
   - Expected vs. actual behavior
   - Environment details (Python version, OS, AWS region)
   - Relevant error messages or logs

---

## ✨ Highlights

- ✅ **Production-ready**: Comprehensive error handling and fallbacks
- ✅ **Well-tested**: Full test suite with pytest
- ✅ **Zero dependencies** on external services (mock data included)
- ✅ **Responsive UI**: Works on all devices
- ✅ **RESTful API**: Easy integration with other systems
- ✅ **Real-time alerting**: Background monitoring thread
- ✅ **Easy deployment**: Single Python file, minimal config

---

**Happy monitoring!** 🎉
