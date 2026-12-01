import time
import json
import logging
import sys
import traceback
from datetime import datetime, timezone

from starlette.datastructures import Headers, QueryParams

audit_logger = logging.getLogger("audit")


class AuditLogMiddleware:
    """Pure ASGI audit logger avoiding BaseHTTPMiddleware task-group and body-buffering overhead."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.time()
        method = scope.get("method", "")
        path = scope.get("path", "")

        client = scope.get("client")
        client_ip = client[0] if client else "Unknown"
        headers = Headers(scope=scope)
        forwarded_for = headers.get("X-Forwarded-For")
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip()

        query_params = dict(QueryParams(scope.get("query_string", b"")))
        for key in query_params:
            lower_key = key.lower()
            if any(sensitive in lower_key for sensitive in ["token", "password", "secret", "key"]):
                query_params[key] = "***MASKED***"

        status_code = 500
        exception_details = None

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            exception_details = "".join(traceback.format_exception(*sys.exc_info()))
            raise
        finally:
            try:
                processing_time_ms = round((time.time() - start_time) * 1000, 2)
                from app.core.request_context import get_request_id

                log_payload = {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "request_id": get_request_id(),
                    "http_method": method,
                    "endpoint": path,
                    "client_ip": client_ip,
                    "status_code": status_code,
                    "processing_time_ms": processing_time_ms,
                    "query_parameters": query_params,
                    "exception_details": exception_details,
                }
                audit_logger.info(json.dumps(log_payload))
            except Exception as log_error:
                print(f"Audit Logging Failed: {log_error}", file=sys.stderr)
