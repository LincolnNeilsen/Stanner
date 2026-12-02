import re
import threading
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config

_sessions: dict[tuple, requests.Session] = {}
_KEY_PARAM = re.compile(r"([?&](?:apikey|api_key|key)=)[^&\s'\"]+", re.IGNORECASE)


def session(retries: int = 4, backoff: float = 2) -> requests.Session:
    key = (retries, backoff)
    if key not in _sessions:
        s = requests.Session()
        retry = Retry(
            total=retries,
            backoff_factor=backoff,
            backoff_max=120,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
            respect_retry_after_header=True,
        )
        s.mount("https://", HTTPAdapter(max_retries=retry))
        s.headers["User-Agent"] = config.USER_AGENT
        _sessions[key] = s
    return _sessions[key]


class RateLimiter:

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            delta = time.monotonic() - self._last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last = time.monotonic()


def get(url, *, params=None, headers=None, limiter: RateLimiter | None = None, ok404=False,
        retries: int = 4, backoff: float = 2, timeout: float = 30):
    if limiter:
        limiter.wait()
    try:
        r = session(retries, backoff).get(url, params=params, headers=headers, timeout=timeout)
        if ok404 and r.status_code == 404:
            return None
        r.raise_for_status()
    except requests.RequestException as e:
        raise type(e)(redact(str(e)), response=e.response) from None
    return r


def redact(text: str) -> str:
    return _KEY_PARAM.sub(r"\1***", text)
