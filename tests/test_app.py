import os
import time

import pytest

os.environ["USE_MOCK"] = "true"

import app as monitor  # noqa: E402


@pytest.fixture(autouse=True)
def reset_global_state():
    with monitor._lock:
        monitor._log_store.clear()
        monitor._alert_log.clear()
        monitor._error_times.clear()
        monitor._seen_error_event_ids.clear()
        monitor._seen_error_event_order.clear()
        monitor._last_alert_at = 0.0
    yield
    with monitor._lock:
        monitor._log_store.clear()
        monitor._alert_log.clear()
        monitor._error_times.clear()
        monitor._seen_error_event_ids.clear()
        monitor._seen_error_event_order.clear()
        monitor._last_alert_at = 0.0


@pytest.fixture()
def client():
    monitor.app.config["TESTING"] = True
    return monitor.app.test_client()


def make_log(message, timestamp="2026-05-10 14:30:00 UTC", event_id="event-1"):
    return {
        "event_id": event_id,
        "timestamp": timestamp,
        "message": message,
        "source": "test-stream",
        "ingested_at": "2026-05-10T14:30:00+00:00",
    }


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("ERROR database timeout", "error"),
        ("CRITICAL memory exhausted", "error"),
        ("HTTP 500 Internal Server Error", "error"),
        ("HTTP 404 Not Found", "error"),
        ("WARNING latency above threshold", "warning"),
        ("INFO request completed", "info"),
    ],
)
def test_classify_log(message, expected):
    assert monitor.classify_log(message) == expected


def test_analyze_logs_counts_levels_and_error_chart():
    logs = [
        make_log("ERROR first failure", "2026-05-10 14:30:12 UTC", "event-1"),
        make_log("HTTP 500 second failure", "2026-05-10 14:30:50 UTC", "event-2"),
        make_log("WARNING slow query", "2026-05-10 14:31:00 UTC", "event-3"),
        make_log("INFO healthy", "2026-05-10 14:32:00 UTC", "event-4"),
    ]

    stats = monitor.analyze_logs(logs)

    assert stats["total"] == 4
    assert stats["errors"] == 2
    assert stats["warnings"] == 1
    assert stats["infos"] == 1
    assert stats["chart_data"] == {
        "labels": ["2026-05-10 14:30"],
        "counts": [2],
    }
    assert [log["level"] for log in logs] == ["error", "error", "warning", "info"]


def test_status_endpoint_reports_running_mock_mode(client):
    response = client.get("/api/status")

    assert response.status_code == 200
    assert response.json["status"] == "running"
    assert response.json["mode"] == "mock"
    assert response.json["alert_threshold"] == monitor.ALERT_THRESHOLD


def test_logs_endpoint_returns_stats_and_honors_limit(client, monkeypatch):
    sample_logs = [
        make_log("ERROR failure", "2026-05-10 14:30:00 UTC", "event-1"),
        make_log("WARNING slow", "2026-05-10 14:31:00 UTC", "event-2"),
        make_log("INFO ok", "2026-05-10 14:32:00 UTC", "event-3"),
    ]
    monkeypatch.setattr(monitor, "fetch_cloudwatch_logs", lambda limit=50: sample_logs[:limit])

    response = client.get("/api/logs?limit=2")

    assert response.status_code == 200
    assert len(response.json["logs"]) == 2
    assert response.json["stats"]["total"] == 2
    assert response.json["stats"]["errors"] == 1
    assert response.json["stats"]["warnings"] == 1


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("limit=abc", "limit must be an integer"),
        ("limit=-5", "limit must be between 1 and 500"),
        ("limit=501", "limit must be between 1 and 500"),
    ],
)
def test_logs_endpoint_rejects_invalid_limits(client, query, message):
    response = client.get(f"/api/logs?{query}")

    assert response.status_code == 400
    assert response.json["error"] == message


def test_logs_endpoint_filters_by_level(client, monkeypatch):
    sample_logs = [
        make_log("ERROR failure", event_id="event-1"),
        make_log("WARNING slow", event_id="event-2"),
        make_log("INFO ok", event_id="event-3"),
    ]
    monkeypatch.setattr(monitor, "fetch_cloudwatch_logs", lambda limit=50: sample_logs)

    response = client.get("/api/logs?level=error")

    assert response.status_code == 200
    assert len(response.json["logs"]) == 1
    assert response.json["logs"][0]["level"] == "error"
    assert response.json["stats"]["errors"] == 1


def test_cloudwatch_fetch_falls_back_to_mock_when_client_unavailable(monkeypatch):
    fallback_logs = [make_log("INFO fallback", event_id="fallback-1")]

    monkeypatch.setattr(monitor, "USE_MOCK", False)
    monkeypatch.setattr(monitor, "_get_boto3_client", lambda: None)
    monkeypatch.setattr(monitor, "generate_mock_logs", lambda limit: fallback_logs)

    assert monitor.fetch_cloudwatch_logs(limit=10) == fallback_logs


def test_cloudwatch_fetch_falls_back_to_mock_when_aws_call_fails(monkeypatch):
    fallback_logs = [make_log("INFO fallback", event_id="fallback-1")]

    class FailingClient:
        def filter_log_events(self, **kwargs):
            raise RuntimeError("cloudwatch unavailable")

    monkeypatch.setattr(monitor, "USE_MOCK", False)
    monkeypatch.setattr(monitor, "_get_boto3_client", lambda: FailingClient())
    monkeypatch.setattr(monitor, "generate_mock_logs", lambda limit: fallback_logs)

    assert monitor.fetch_cloudwatch_logs(limit=10) == fallback_logs


def test_alert_rate_tracking_counts_unique_error_events_once():
    log = make_log("ERROR repeated", event_id="same-event")

    assert monitor._remember_error_event(log, observed_at=time.time()) is True
    assert monitor._remember_error_event(log, observed_at=time.time()) is False
    assert len(monitor._error_times) == 1


def test_trigger_backup_refreshes_in_memory_store(client, monkeypatch):
    sample_logs = [
        make_log("ERROR failure", event_id="event-1"),
        make_log("INFO ok", event_id="event-2"),
    ]
    monkeypatch.setattr(monitor, "fetch_cloudwatch_logs", lambda limit=50: sample_logs)

    response = client.post("/api/trigger-backup")

    assert response.status_code == 200
    assert response.json == {"status": "ok", "fetched": 2}
    assert len(monitor._log_store) == 2
