import threading
import time

import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

# Collapse the burst of identical SAP reads from dashboard, notifications, and the monitor.
_GET_CACHE = {}
_GET_CACHE_LOCK = threading.Lock()
_GET_CACHE_TTL = 30


class SAPClient:
    def __init__(self):
        self.base_url = settings.SAP_CONFIG["BASE_URL"]
        self.auth = (
            settings.SAP_CONFIG["USERNAME"],
            settings.SAP_CONFIG["PASSWORD"],
        )
        self.verify = settings.SAP_CONFIG["VERIFY_SSL"]
        self.timeout = (15, 30)

    def get(self, endpoint, params=None):
        cache_key = (endpoint, tuple(sorted((params or {}).items())))
        now = time.monotonic()
        with _GET_CACHE_LOCK:
            cached = _GET_CACHE.get(cache_key)
            if cached and now - cached[0] < _GET_CACHE_TTL:
                return cached[1]

        url = f"{self.base_url}{endpoint}"
        try:
            # import pdb; pdb.set_trace()
            response = requests.get(
                url,
                auth=self.auth,
                params=params,
                headers={"Accept": "application/json"},
                verify=self.verify,
                timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.RequestException as e:
            logger.error(f"SAP API Error: {str(e)}")
            raise

        with _GET_CACHE_LOCK:
            _GET_CACHE[cache_key] = (time.monotonic(), data)
        return data

    def post(self, endpoint, payload):
        url = f"{self.base_url}{endpoint}"
        try:
            response = requests.post(
                url,
                auth=self.auth,
                json=payload,
                verify=self.verify,
                timeout=self.timeout
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error(f"SAP API Error: {str(e)}")
            raise

    def get_badge_number(self):
        """Get badge number from SAP"""
        endpoint = "/sap/opu/odata4/iwngw/notification/default/iwngw/notification_srv/0001/GetBadgeNumber()"
        return self.get(endpoint)

    def get_notifications(self):
        """Get notifications from SAP"""
        endpoint = "/sap/opu/odata4/iwngw/notification/default/iwngw/notification_srv/0001/Notifications"
        return self.get(endpoint)

    def check_connection(self):
        """Check if SAP server is reachable"""
        try:
            result = self.get_badge_number()
            return {
                "status": "connected",
                "message": "SAP server is reachable",
                "data": result
            }
        except Exception as e:
            return {
                "status": "disconnected",
                "message": f"Connection failed: {str(e)}",
                "data": None
            }
