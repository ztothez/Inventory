from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from threading import Lock
from time import time

from fastapi import Request
from starlette.responses import Response

_metrics_lock = Lock()
_request_counts: Counter[tuple[str, str, int]] = Counter()
_request_duration_seconds = 0.0


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "method", "path", "status_code", "duration_ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, separators=(",", ":"))


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())


def route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", request.url.path)


def record_request(request: Request, status_code: int, duration_seconds: float) -> None:
    global _request_duration_seconds
    method = request.method
    path = route_template(request)
    with _metrics_lock:
        _request_counts[(method, path, status_code)] += 1
        _request_duration_seconds += duration_seconds

    logging.getLogger("app.request").info(
        "request_completed",
        extra={
            "request_id": getattr(request.state, "request_id", None),
            "method": method,
            "path": path,
            "status_code": status_code,
            "duration_ms": round(duration_seconds * 1000, 2),
        },
    )


def metrics_response() -> Response:
    with _metrics_lock:
        counts = list(_request_counts.items())
        duration = _request_duration_seconds

    lines = [
        "# HELP pipe_system_http_requests_total Total HTTP requests by method, path, and status.",
        "# TYPE pipe_system_http_requests_total counter",
    ]
    for (method, path, status_code), count in sorted(counts):
        lines.append(
            'pipe_system_http_requests_total{{method="{}",path="{}",status_code="{}"}} {}'.format(
                method,
                path,
                status_code,
                count,
            )
        )
    lines.extend(
        [
            "# HELP pipe_system_http_request_duration_seconds_sum Total request duration in seconds.",
            "# TYPE pipe_system_http_request_duration_seconds_sum counter",
            f"pipe_system_http_request_duration_seconds_sum {duration:.6f}",
            "# HELP pipe_system_process_start_time_seconds Process start time.",
            "# TYPE pipe_system_process_start_time_seconds gauge",
            f"pipe_system_process_start_time_seconds {_PROCESS_START:.6f}",
        ]
    )
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


_PROCESS_START = time()
