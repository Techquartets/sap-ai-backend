"""
Real-time SAP data streaming and monitoring service
"""

import threading
import time
import json
from typing import Callable, Dict, List, Optional
from datetime import datetime
from .sap_client import SAPClient
import logging

logger = logging.getLogger(__name__)


class RealtimeSAPMonitor:
    """Monitor SAP data in real-time and trigger callbacks"""

    def __init__(self, poll_interval: int = 30):
        self.sap_client = SAPClient()
        self.poll_interval = poll_interval
        self.is_running = False
        self.monitor_thread = None
        self.callbacks: List[Callable] = []
        self.last_data: Dict = {}
        self.connection_status = "unknown"

    def add_callback(self, callback: Callable):
        """Add a callback function to be called when data changes"""
        self.callbacks.append(callback)

    def remove_callback(self, callback: Callable):
        """Remove a callback function"""
        if callback in self.callbacks:
            self.callbacks.remove(callback)

    def _notify_callbacks(self, data: Dict):
        """Notify all registered callbacks"""
        for callback in self.callbacks:
            try:
                callback(data)
            except Exception as e:
                logger.error(f"Callback error: {str(e)}")

    def _poll_sap(self):
        """Poll SAP server for updates"""
        while self.is_running:
            try:
                # Check connection
                check_result = self.sap_client.check_connection()
                self.connection_status = check_result["status"]

                if check_result["status"] == "connected":
                    # Get badge number
                    badge_data = self.sap_client.get_badge_number()
                    
                    # Get notifications
                    notifications = self.sap_client.get_notifications()

                    current_data = {
                        "timestamp": datetime.now().isoformat(),
                        "status": "connected",
                        "badge": badge_data,
                        "notifications": notifications,
                    }

                    # Check if data has changed
                    if current_data != self.last_data:
                        self.last_data = current_data
                        self._notify_callbacks(current_data)
                        logger.info(f"SAP data updated: {current_data}")
                else:
                    self._notify_callbacks({
                        "timestamp": datetime.now().isoformat(),
                        "status": "disconnected",
                        "message": check_result["message"]
                    })

            except Exception as e:
                logger.error(f"Poll error: {str(e)}")
                self._notify_callbacks({
                    "timestamp": datetime.now().isoformat(),
                    "status": "error",
                    "message": str(e)
                })

            time.sleep(self.poll_interval)

    def start(self):
        """Start monitoring SAP"""
        if not self.is_running:
            self.is_running = True
            self.monitor_thread = threading.Thread(target=self._poll_sap, daemon=True)
            self.monitor_thread.start()
            logger.info("SAP Monitor started")

    def stop(self):
        """Stop monitoring SAP"""
        self.is_running = False
        if self.monitor_thread:
            self.monitor_thread.join()
        logger.info("SAP Monitor stopped")

    def get_current_data(self) -> Dict:
        """Get the current SAP data"""
        return self.last_data

    def get_connection_status(self) -> str:
        """Get current connection status"""
        return self.connection_status


# Global monitor instance
_global_monitor = None


def get_monitor(poll_interval: int = 30) -> RealtimeSAPMonitor:
    """Get or create the global SAP monitor"""
    global _global_monitor
    if _global_monitor is None:
        _global_monitor = RealtimeSAPMonitor(poll_interval)
    return _global_monitor
