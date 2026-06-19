import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ProviderError:
    kind: str   # "429" | "http" | "conn" | "parse" | "stall"
    msg: str
    ts: float = field(default_factory=time.time)
    backoff_until: float = 0.0


class DataStore:
    def __init__(self, sources):
        self._lock   = threading.Lock()
        self._data   = {s: {"times": deque(), "prices": deque()} for s in sources}
        self._errors: dict[str, Optional[ProviderError]] = {s: None for s in sources}

    def record(self, src: str, price: float):
        now = time.time()
        with self._lock:
            if src in self._data:
                self._data[src]["times"].append(now)
                self._data[src]["prices"].append(price)
                self._errors[src] = None

    def record_error(self, src: str, kind: str, msg: str, backoff: float = 0.0):
        with self._lock:
            if src in self._errors:
                self._errors[src] = ProviderError(kind=kind, msg=msg, backoff_until=time.time() + backoff)

    def clear_error(self, src: str):
        with self._lock:
            if src in self._errors:
                self._errors[src] = None

    def snapshot(self, window_sec: int):
        now    = time.time()
        cutoff = now - window_sec
        with self._lock:
            for d in self._data.values():
                while d["times"] and d["times"][0] < cutoff:
                    d["times"].popleft()
                    if d["prices"]:
                        d["prices"].popleft()
            return now, {
                k: {"times": list(v["times"]), "prices": list(v["prices"])}
                for k, v in self._data.items()
            }, dict(self._errors)
