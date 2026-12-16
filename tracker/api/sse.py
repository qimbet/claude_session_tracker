"""M9 SSE event bus: one bounded queue per client, drop-oldest on overflow."""
from __future__ import annotations

import queue
import threading

MAX_QUEUE = 100


class EventBus:
    def __init__(self, maxsize: int = MAX_QUEUE):
        self.maxsize = maxsize
        self._lock = threading.Lock()
        self._subs: list[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(self.maxsize)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, event: str, data) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            while True:
                try:
                    q.put_nowait((event, data))
                    break
                except queue.Full:
                    try:
                        q.get_nowait()  # drop oldest
                    except queue.Empty:
                        pass

    def client_count(self) -> int:
        with self._lock:
            return len(self._subs)
