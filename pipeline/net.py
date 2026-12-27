"""Network helpers: retries with exponential backoff and a JSON disk cache."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import requests

from .config import CACHE_DIR

log = logging.getLogger(__name__)
T = TypeVar("T")

USER_AGENT = "spherex-time-machine/0.1 (+https://github.com/; public outreach tool)"


def retry(fn: Callable[[], T], *, attempts: int = 4, base_delay: float = 2.0, what: str = "") -> T:
    """Call fn(), retrying on any exception with exponential backoff."""
    for i in range(attempts):
        try:
            return fn()
        except (FileNotFoundError, ValueError):
            raise  # permanent: retrying won't help
        except Exception as exc:  # noqa: BLE001 - network code: retry everything else
            if i == attempts - 1:
                raise
            delay = base_delay * (2**i)
            log.warning("%s failed (%s); retry %d/%d in %.0fs", what or fn, exc, i + 1, attempts, delay)
            time.sleep(delay)
    raise AssertionError("unreachable")


def get_json(url: str, params: dict[str, Any] | None = None, timeout: float = 60) -> Any:
    def go() -> Any:
        r = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        return r.json()

    return retry(go, what=f"GET {url}")


def cache_key(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def cached_json(namespace: str, key_parts: tuple, compute: Callable[[], Any]) -> Any:
    """Return compute() cached on disk under data/cache/<namespace>/<hash>.json."""
    path = Path(CACHE_DIR) / namespace / f"{cache_key(*key_parts)}.json"
    if path.exists():
        return json.loads(path.read_text())
    value = compute()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)
    return value
