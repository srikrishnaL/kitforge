"""HTTP for the OpenStreetMap services, with their usage policies built in.

- **Throttle.** At most one request per second to each public OpenStreetMap service
  (Nominatim's absolute limit, also asked of the public Overpass and OSRM servers). Self-hosted
  servers have no delay unless ``min_interval`` is set.
- **Cache.** Identical requests within ``cache_ttl`` seconds are answered from memory.
- **User-Agent.** Every request names osmkit-mcp and its homepage, as the Nominatim policy
  requires (stock library agents get blocked).

No dependencies: the default transport is urllib. Tests pass a fake transport and clock.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from .errors import OSMError

#: (method, url, headers, body) -> (status, headers, body). Raise OSError when unreachable.
Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, Dict[str, str], bytes]]

#: Public servers run by OpenStreetMap volunteers. osmkit never sends them more than one
#: request per second, whatever ``min_interval`` says.
PUBLIC_HOSTS = frozenset({
    "nominatim.openstreetmap.org",
    "overpass-api.de",
    "lz4.overpass-api.de",
    "z.overpass-api.de",
    "overpass.private.coffee",
    "overpass.kumi.systems",
    "maps.mail.ru",
    "router.project-osrm.org",
    "routing.openstreetmap.de",
})
PUBLIC_INTERVAL = 1.0
MAX_BODY = 32 * 1024 * 1024


def _urllib_transport(timeout: float) -> Transport:
    def send(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(MAX_BODY)
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in (err.headers or {}).items()}, err.read() or b""

    return send


def _overpass_error(text: str) -> str:
    """The error lines of an Overpass HTML error page."""
    found = re.findall(r"<strong[^>]*>\s*Error\s*</strong>\s*:?\s*(.*?)</p>", text, re.S | re.I)
    lines = [re.sub(r"<[^>]+>", "", f) for f in found]
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in lines if ln.strip()]
    return "; ".join(lines[:3])


class Http:
    """A small JSON-over-HTTP client with a per-host throttle and a response cache.

    Args:
        user_agent: Sent with every request.
        timeout: Seconds per request.
        cache_ttl: Seconds to keep answers (0 turns the cache off).
        cache_size: Most answers to keep.
        min_interval: Seconds between requests to the same self-hosted server. Public
            OpenStreetMap servers always get at least one second.
        transport, clock, sleep: Replace the network and time (used by tests).
    """

    def __init__(self, user_agent: str, *, timeout: float = 30.0, cache_ttl: float = 86400.0,
                 cache_size: int = 512, min_interval: float = 0.0,
                 transport: Optional[Transport] = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.user_agent = user_agent
        self.cache_ttl = max(0.0, cache_ttl)
        self.cache_size = max(1, cache_size)
        self.min_interval = max(0.0, min_interval)
        self.send = transport or _urllib_transport(timeout)
        self.clock = clock
        self.sleep = sleep
        self.requests = 0  # sent to the network, for tests and `osmkit-mcp check`
        self._cache: "OrderedDict[Tuple[str, str, bytes], Tuple[float, Any]]" = OrderedDict()
        self._cache_lock = threading.Lock()
        self._hosts: Dict[str, Tuple[threading.Lock, list]] = {}
        self._hosts_lock = threading.Lock()

    def interval_for(self, host: str) -> float:
        host = host.lower()
        if host in PUBLIC_HOSTS:
            return max(PUBLIC_INTERVAL, self.min_interval)
        return self.min_interval

    def _wait_turn(self, host: str) -> threading.Lock:
        with self._hosts_lock:
            lock, last = self._hosts.setdefault(host, (threading.Lock(), [None]))
        lock.acquire()
        interval = self.interval_for(host)
        if last[0] is not None and interval > 0:
            wait = last[0] + interval - self.clock()
            if wait > 0:
                self.sleep(wait)
        return lock

    def _mark_sent(self, host: str) -> None:
        self._hosts[host][1][0] = self.clock()

    def get_json(self, service: str, url: str, params: Optional[Mapping[str, Any]] = None) -> Any:
        query = urllib.parse.urlencode([(k, v) for k, v in (params or {}).items() if v not in (None, "")])
        full = f"{url}?{query}" if query else url
        return self.request(service, "GET", full)

    def post_form(self, service: str, url: str, form: Mapping[str, str]) -> Any:
        return self.request(service, "POST", url, urllib.parse.urlencode(form).encode())

    def request(self, service: str, method: str, url: str, body: Optional[bytes] = None) -> Any:
        """Send one request (or answer it from the cache) and return the parsed JSON."""
        key = (method, url, body or b"")
        now = self.clock()
        if self.cache_ttl:
            with self._cache_lock:
                hit = self._cache.get(key)
                if hit and hit[0] > now:
                    self._cache.move_to_end(key)
                    return hit[1]
        host = urllib.parse.urlsplit(url).hostname or ""
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        lock = self._wait_turn(host)
        try:
            try:
                self.requests += 1
                status, resp_headers, data = self.send(method, url, headers, body)
            except (OSError, ValueError) as err:
                reason = getattr(err, "reason", None) or err
                raise OSMError(f"Could not reach {service} at {host}: {reason}. Check the network, "
                               f"or point osmkit at another {service} server (see the README).") from None
            finally:
                self._mark_sent(host)
        finally:
            lock.release()
        result = self._parse(service, host, status, resp_headers, data)
        if self.cache_ttl:
            with self._cache_lock:
                self._cache[key] = (self.clock() + self.cache_ttl, result)
                self._cache.move_to_end(key)
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
        return result

    def _parse(self, service: str, host: str, status: int, headers: Mapping[str, str],
               data: bytes) -> Any:
        text = data.decode("utf-8", "replace")
        parsed: Any = None
        if text.lstrip()[:1] in ("{", "["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if 200 <= status < 300 and parsed is not None:
            return parsed
        # OSRM answers bad input with 400 and a JSON body like {"code": "NoRoute", ...}.
        if isinstance(parsed, dict) and "code" in parsed and service == "OSRM":
            return parsed
        detail = ""
        if isinstance(parsed, dict):
            err = parsed.get("error")
            detail = (err.get("message") if isinstance(err, dict) else err) or parsed.get("message") or ""
        elif service == "Overpass":
            detail = _overpass_error(text)
        detail = f" ({str(detail)[:300]})" if detail else ""
        if status == 429:
            retry = headers.get("retry-after")
            when = f" Retry after {retry} seconds." if retry else ""
            raise OSMError(f"{service} at {host} is rate limiting these requests (HTTP 429).{when} "
                           f"For heavy use, run your own {service} server and set its URL.",
                           status=status)
        if status in (403, 418) and service == "Nominatim":
            raise OSMError(f"Nominatim at {host} refused the request (HTTP {status}){detail}. The "
                           "public server blocks bulk use and requests without a real User-Agent; "
                           "set OSMKIT_EMAIL to your contact address, or use your own Nominatim.",
                           status=status)
        if status == 400 and service == "Overpass":
            raise OSMError(f"Overpass rejected the query{detail or ' (syntax error)'}. Fix the "
                           "Overpass QL and try again.", status=status)
        if status in (502, 503, 504):
            raise OSMError(f"{service} at {host} is busy or timed out (HTTP {status}){detail}. Try "
                           "again in a minute, narrow the search (smaller radius or area), or use "
                           "another server.", status=status)
        if 200 <= status < 300:
            raise OSMError(f"{service} at {host} sent a reply that is not JSON. Is the URL right?",
                           status=status)
        raise OSMError(f"{service} at {host} answered HTTP {status}{detail}.", status=status)


def build_user_agent(version: str, contact: str = "", custom: str = "") -> str:
    if custom.strip():
        return custom.strip()
    extra = f"; {contact.strip()}" if contact.strip() else ""
    return f"osmkit-mcp/{version} (+https://github.com/srikrishnaL/kitforge{extra})"


def quote_coords(points: Sequence[Tuple[float, float]]) -> str:
    """OSRM's ``lon,lat;lon,lat`` path segment from (lat, lon) pairs."""
    def num(x: float) -> str:
        return (f"{x:.6f}".rstrip("0").rstrip(".")) or "0"

    return ";".join(f"{num(lon)},{num(lat)}" for lat, lon in points)
