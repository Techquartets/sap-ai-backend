"""
Notification APIs backed by the existing SAP notification integration.
"""

from __future__ import annotations

import json
import logging
import time

from django.core.cache import cache
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .odata_builder import extract_odata_records, pick_field
from .services.sap_client import SAPClient
logger = logging.getLogger(__name__)

STREAM_POLL_SECONDS = 30
NOTIFICATION_CACHE_KEY = "sap_notifications"
NOTIFICATION_CACHE_TTL = 30

PRIORITY_TO_SEVERITY = {
    "HIGH": "CRITICAL",
    "CRITICAL": "CRITICAL",
    "MEDIUM": "WARNING",
    "LOW": "INFO",
    "NEUTRAL": "INFO",
}


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0", ""):
            return False
        return False
    return False


def _badge_count(payload):
    if isinstance(payload, dict) and "value" in payload:
        try:
            return int(payload.get("value") or 0)
        except (TypeError, ValueError):
            return None
    if isinstance(payload, (int, float)):
        return int(payload)
    return None


def _map_notification(record):
    notif_id = pick_field(record, ["Id", "id"])
    if notif_id in (None, ""):
        return None

    text = pick_field(record, ["Text", "text"], "") or ""
    subtitle = pick_field(record, ["SubTitle", "subtitle"], "") or ""
    sensitive = pick_field(record, ["SensitiveText"], "") or ""
    type_desc = pick_field(record, ["NotificationTypeDesc"], "") or ""
    priority = str(pick_field(record, ["Priority", "priority"], "") or "").upper()
    is_read = pick_field(record, ["IsRead", "isRead", "read"], False)

    return {
        "id": str(notif_id),
        "title": text or subtitle or type_desc,
        "message": subtitle or sensitive or type_desc or text,
        "type": pick_field(record, ["NotificationTypeKey", "type"], "") or "",
        "severity": PRIORITY_TO_SEVERITY.get(priority, "INFO"),
        "read": _as_bool(is_read),
        "createdAt": pick_field(record, ["CreatedAt", "createdAt"]),
    }


def load_notifications():
    """Fetch and normalize SAP notifications with caching."""

    cached = cache.get(NOTIFICATION_CACHE_KEY)

    if cached is not None:
        return cached

    client = SAPClient()
    raw = client.get_notifications()

    notifications = []

    for record in extract_odata_records(raw):
        mapped = _map_notification(record)
        if mapped:
            notifications.append(mapped)

    unread_count = _badge_count(client.get_badge_number())

    if unread_count is None:
        unread_count = sum(
            1 for item in notifications if not item["read"]
        )

    payload = {
        "notifications": notifications,
        "unreadCount": unread_count,
    }

    cache.set(
        NOTIFICATION_CACHE_KEY,
        payload,
        NOTIFICATION_CACHE_TTL
    )

    return payload


@csrf_exempt
@require_http_methods(["GET"])
def notifications_list(request):
    try:
        return JsonResponse(load_notifications())
    except Exception as exc:
        logger.error("Failed to load SAP notifications: %s", exc)
        return JsonResponse({"error": str(exc)}, status=502)


@csrf_exempt
@require_http_methods(["GET"])
def notifications_stream(request):
    """
    Server-Sent Events stream of SAP notifications.
    Uses the same StreamingHttpResponse pattern as the existing realtime stream.
    """

    def event_stream():
        seen_ids = set()
        initialized = False
        try:
            while True:
                try:
                    payload = load_notifications()
                    current_ids = {item["id"] for item in payload["notifications"]}
                    if not initialized:
                        yield (
                            "event: connected\n"
                            f"data: {json.dumps({'unreadCount': payload['unreadCount']})}\n\n"
                        )
                        seen_ids = current_ids
                        initialized = True
                    else:
                        for item in payload["notifications"]:
                            if item["id"] not in seen_ids:
                                yield (
                                    "event: notification\n"
                                    f"data: {json.dumps(item)}\n\n"
                                )
                        seen_ids |= current_ids
                    # Comment frames keep the SSE connection alive and flush WSGI buffers.
                    yield ": keepalive\n\n"
                except GeneratorExit:
                    raise
                except Exception as exc:
                    logger.error("Notification stream poll failed: %s", exc)
                time.sleep(STREAM_POLL_SECONDS)
        except GeneratorExit:
            pass

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response
