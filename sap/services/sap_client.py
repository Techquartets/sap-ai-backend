import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)


class SAPClient:
    def __init__(self):
        self.base_url = settings.SAP_CONFIG["BASE_URL"]
        self.auth = (
            settings.SAP_CONFIG["USERNAME"],
            settings.SAP_CONFIG["PASSWORD"],
        )
        self.verify = settings.SAP_CONFIG["VERIFY_SSL"]
        self.timeout = 60

    def get(self, endpoint, params=None):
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
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error(f"SAP API Error: {str(e)}")
            raise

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