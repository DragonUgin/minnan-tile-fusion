import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any


def nearest_rank(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


class MetricsRegistry:
    def __init__(self, capacity: int = 10_000) -> None:
        self._capacity = capacity
        self._http: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=capacity))
        self._counters: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()

    def observe_http(self, route: str, method: str, status: int, elapsed: float) -> None:
        key = f"{method} {route}"
        with self._lock:
            self._http[key].append(elapsed * 1000)
            self._counters[f"http.{status // 100}xx"] += 1

    def increment(self, name: str) -> None:
        with self._lock:
            self._counters[name] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            http = {key: list(values) for key, values in self._http.items()}
            counters = dict(self._counters)
        return {
            "http": [
                {
                    "route": key,
                    "sample_count": len(values),
                    "unit": "ms",
                    "p50": nearest_rank(values, 0.50),
                    "p95": nearest_rank(values, 0.95),
                }
                for key, values in sorted(http.items())
            ],
            "counters": counters,
            "collection": "in_memory_since_process_start",
        }


class RequestTimer:
    def __init__(self, callback: Callable[[float], None]) -> None:
        self._callback = callback
        self._started = 0.0

    def __enter__(self) -> "RequestTimer":
        self._started = time.perf_counter()
        return self

    def __exit__(self, *args: Any) -> None:
        self._callback(time.perf_counter() - self._started)