import queue
import threading
from collections import defaultdict


class NotificationSSEHub:
    """In-process pub/sub for pushing notifications to connected SSE clients."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers = defaultdict(list)

    def subscribe(self, user_id):
        q = queue.Queue()
        with self._lock:
            self._subscribers[user_id].append(q)
        return q

    def unsubscribe(self, user_id, q):
        with self._lock:
            subs = self._subscribers.get(user_id, [])
            if q in subs:
                subs.remove(q)
            if not subs:
                self._subscribers.pop(user_id, None)

    def publish(self, user_id, notification_dict):
        with self._lock:
            subs = list(self._subscribers.get(user_id, []))
        for q in subs:
            try:
                q.put_nowait(notification_dict)
            except queue.Full:
                pass


hub = NotificationSSEHub()
