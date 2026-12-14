"""The one way out to the network, and the one privacy gate. WORKSTREAM C owns this file.

`may_lookup` decides whether an item may be looked up online at all. `HttpTransport`
is the only code that opens a connection. It is anonymous by construction:

* it never reads the environment (no key, token, email or proxy variable);
* it sends two headers it chose itself, User-Agent and Accept, and nothing else;
* it refuses a URL that carries a credential, a `mailto` or a key parameter.

It paces each host across processes through a locked state file (so five separate
command runs in a row still keep arXiv to one request per 3.1 s), retries a 429 or a
network failure with backoff, gives a 502, 503 or 504 one quick retry and then rests the
host for minutes (so later requests are deferred at once), honours Retry-After, caches
answers on disk for a day, keeps the OpenAlex
daily budget, and writes one line per real request to the outbound log. A backoff,
Retry-After or rest that one process records also holds back the requests other
processes booked before it and are still waiting to send (the host's `epoch`).
It never raises on a network failure: it returns a response with status 0.

`ReplayTransport` serves recorded responses in tests. `RecordingTransport` wraps a
transport and saves what came back; only tests/sources/record_fixtures.py uses it.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import __version__
from .config import Config
from .contracts import USER_AGENT
from .errors import BSError
from .fsutil import append_jsonl, read_json, write_json_atomic
from .model import Entry, Probe
from .paths import DataPaths

# --------------------------------------------------------------------------- the privacy gate


def has_public_id(subject: Entry | Probe) -> bool:
    """Does the item carry an identifier a public source issued (DOI, arXiv, ACL, OpenAlex, dblp)?"""
    return not subject.ids.is_empty()


def may_lookup(subject: Entry | Probe, config: Config) -> bool:
    """May this item's metadata be looked up online?

    Never for a draft (unpublished work), an unsure or personal file, a merged
    entry, or when the researcher has switched sources off. Never for an own
    paper whose kind is still unconfirmed and that has no public identifier: it
    may be an unpublished draft, and its title must not leave the machine.
    Every caller of a source asks here first.
    """
    if config.offline:
        return False
    if isinstance(subject, Probe):
        return subject.verdict == "paper"
    if subject.merged_into or subject.kind == "draft":
        return False
    if subject.kind == "own-paper" and not subject.kind_confirmed and not has_public_id(subject):
        return False
    return True


def may_search_title(entry: Entry, config: Config, confirmed_by_id: bool = False) -> bool:
    """May this entry's TITLE be sent to a source as a search query?

    A title search tells the source what the work is called, so it is stricter
    than an identifier lookup (which sends only an ID the source issued itself):

    * never when `may_lookup` refuses (a draft, a merged entry, sources switched off);
    * a reference or a lead: yes, it is somebody's published work;
    * anything else (an own paper, confirmed or not): only when an identifier
      lookup in this same resolve call has already confirmed a public record of
      the work. Without that, the paper may be unpublished and its title stays here.

    The resolver asks here before its title-match step; nothing else sends a title.
    """
    if not may_lookup(entry, config):
        return False
    if entry.kind in ("reference", "lead"):
        return True
    return bool(confirmed_by_id)


# --------------------------------------------------------------------------- policy

OPENALEX_HOST = "api.openalex.org"
# Seconds between request starts, per host. arXiv: documented 1 per 3 s. Crossref: one list
# query per 2 s answered every time, 1 per second drew a 429 (source-reachability.md, 2026-12-01).
# dblp SPARQL: its robots.txt asks Crawl-delay: 10. CORE: no refusal at 1 per 3 s (ticket #17).
HOST_INTERVAL = {"export.arxiv.org": 3.1, "arxiv.org": 3.1, "api.crossref.org": 2.0, OPENALEX_HOST: 0.2,
                 "sparql.dblp.org": 10.0, "api.core.ac.uk": 3.1}
DEFAULT_INTERVAL = 1.0
_BUCKET = {"export.arxiv.org": "arxiv.org"}      # arXiv's API and site share one pace

RETRY_STATUSES = (429, 502, 503, 504)
SERVER_STATUSES = (502, 503, 504)                # a server in trouble: one quick retry, then the host rests
MAX_ATTEMPTS = 3
RETRY_AFTER_MAX = 60.0                           # the longest a 429's Retry-After is waited out in the command
SERVER_RETRY_DELAY = 3.0                         # the one retry after a 502, 503 or 504 (or the host's pace)
SERVER_WAIT_MAX = 5.0                            # a longer Retry-After on a 5xx rests the host instead
REST_MAX = 3600.0
TIMEOUT = 30.0
MAX_BODY = 16_000_000
CACHE_TTL = 24 * 3600.0                          # arXiv asks for at most one identical query a day
CACHEABLE = (200, 404)
CACHE_MAX_BODY = 8_000_000
MAX_QUEUE = 300.0                                # a damaged state file can never park a request for longer
MAX_REBOOK = 10                                  # new bookings after other processes' refusals, per attempt

# OpenAlex gives every IP $0.10 a day: a search costs $0.001, a filter $0.0001, an ID lookup nothing.
OPENALEX_SEARCH_USD = 0.001
OPENALEX_FILTER_USD = 0.0001
OPENALEX_FLOOR_USD = 0.005                       # leave this much for whoever else shares the IP
UNLIMITED = 10 ** 9

# How long a host is left alone after it refused, in seconds. A server error rests the host for
# minutes: during an outage every later request, from any process, is deferred at once instead of
# each one waiting through its own retries (the dry run of 2026-12-14 lost two minutes a search).
COOLOFF = {"rate_limited": 300.0, "blocked": 3600.0, "needs_auth_or_forbidden": 900.0,
           "server_error": 300.0, "network_error": 60.0}

BLOCK_MARKERS = ("anubis", "access denied", "verifying your browser", "just a moment", "cf-chl", "captcha",
                 "are you a robot", "not a bot", "/challenge", "enable javascript", "proof-of-work")

# A request is anonymous. A URL that names one of these is refused, never sent.
_FORBIDDEN_PARAMS = {"api_key", "apikey", "api-key", "key", "token", "access_token", "auth", "password",
                     "mailto", "email"}

_KEPT_HEADER = ("rate", "limit", "retry", "cost", "budget", "quota", "content-type", "location")


def _keep_header(name: str) -> bool:
    n = name.lower()
    return n not in ("set-cookie", "cookie", "authorization") and any(k in n for k in _KEPT_HEADER)


def default_user_agent() -> str:
    return USER_AGENT.format(version=__version__)


def host_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def _bucket(host: str) -> str:
    return _BUCKET.get(host, host)


# --------------------------------------------------------------------------- the response


@dataclass
class HttpResponse:
    """What came back. `status` 0 means nothing came back; `error` then says why,
    as "<code>: <detail>" with code network, cooling-off, offline or refused."""
    status: int = 0
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    url: str = ""
    from_cache: bool = False
    error: str = ""
    accept: str = "application/json"
    redirects: list = field(default_factory=list)

    def header(self, name: str, default: str | None = None) -> str | None:
        low = name.lower()
        for k, v in self.headers.items():
            if k.lower() == low:
                return v
        return default

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        """The body as JSON, or None when it is not JSON."""
        try:
            return json.loads(self.body.decode("utf-8"))
        except Exception:
            return None


def classify(response, accept: str | None = None) -> tuple[str, str | None]:
    """What kind of answer is this? Returns (outcome, reason).

    Outcomes: ok, not_found, rate_limited, blocked (a bot check or block page:
    HTML when an API answer was asked for, or a challenge marker),
    needs_auth_or_forbidden, client_error, server_error, network_error,
    cooling_off, offline, refused, unknown.
    """
    error = getattr(response, "error", "") or ""
    status = response.status
    if not status:
        code = error.split(":", 1)[0]
        return {"cooling-off": "cooling_off", "offline": "offline", "refused": "refused"}.get(code, "network_error"), \
            error or None
    accept = accept or getattr(response, "accept", None) or "application/json"
    headers = response.headers or {}
    ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "") or ""
    text = (response.body or b"")[:20000].decode("utf-8", "replace").lower()
    marker = next((m for m in BLOCK_MARKERS if m in text), None)
    wants_api = "html" not in accept
    html_back = "html" in ctype.lower()
    if status == 429:
        return "rate_limited", None
    if wants_api and html_back and (marker or status in (200, 202, 403, 503)):
        return "blocked", f"HTML instead of an API answer (marker: {marker})"
    if any("challenge" in str(u) for _, u in (getattr(response, "redirects", None) or [])):
        return "blocked", "redirected to a browser challenge"
    if status in (401, 403):
        return ("blocked", f"{status} with marker {marker}") if marker else ("needs_auth_or_forbidden", None)
    if status == 404:
        return "not_found", None
    if 400 <= status < 500:
        return "client_error", None
    if status >= 500:
        return "server_error", None
    if 200 <= status < 400:
        return "ok", None
    return "unknown", None


def retry_after_seconds(response, now: float | None = None) -> float | None:
    """The Retry-After header in seconds (a number or an HTTP date), or None."""
    raw = None
    for k, v in (response.headers or {}).items():
        if k.lower() == "retry-after":
            raw = str(v).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, when.timestamp() - (time.time() if now is None else now))
    except Exception:
        return None


# --------------------------------------------------------------------------- public addresses only
# The clients build URLs for these hosts themselves. Any other URL came from somewhere else (a PDF
# link a source's record named, a redirect target), so it is untrusted: before anything is sent to
# it, `check_public_url` makes sure it can only reach the public web, never this machine, the local
# network, a router or a cloud metadata address (169.254.169.254).
FIXED_HOSTS = frozenset({OPENALEX_HOST, "export.arxiv.org", "arxiv.org", "api.crossref.org", "api.core.ac.uk",
                         "sparql.dblp.org", "ccfddl.com"})
_HTTPS_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})     # always serve https
_UNSAFE_FIX = ("Only public web addresses on the usual ports are fetched. If you trust the link, open it in a "
               "browser yourself and save the file into one of your paper folders.")


class UnsafeUrl(BSError):
    code = "UNSAFE_URL"


def _unsafe(why: str) -> UnsafeUrl:
    return UnsafeUrl(f"Refused to send a request: {why}.", _UNSAFE_FIX)


def _is_public(address) -> bool:
    """A global unicast address. An IPv4-mapped IPv6 address is judged by the IPv4 address inside it."""
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return bool(address.is_global and not (address.is_multicast or address.is_reserved or address.is_unspecified
                                           or address.is_loopback or address.is_link_local or address.is_private))


def check_public_url(url: str, *, resolve: bool = True) -> None:
    """Raise UnsafeUrl unless `url` is http(s), on port 80 or 443, with no login, on public addresses only.

    A bare IP address is checked as it is; a name is resolved (`socket.getaddrinfo`) and every
    address it gives must be public: no loopback, private, link-local, multicast, reserved or
    unspecified address, in IPv4 or IPv6 (IPv4-mapped included). `resolve=False` skips the lookup
    (a transport with a fake opener connects to nothing). A failed lookup raises the OSError: the
    request could not have been sent either, and the caller reports it as a network problem.

    Known limit: DNS rebinding. The name is resolved here and again when urllib connects, and a
    hostile name server could answer differently the second time. Pinning the address checked
    here for the connection is out of scope.
    """
    try:
        parts = urllib.parse.urlsplit(str(url))
        port = parts.port
    except ValueError:
        raise _unsafe("it is not a well-formed URL") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise _unsafe(f"only http and https are fetched, not {scheme or 'a bare path'}")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise _unsafe("the URL carries a login")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise _unsafe("the URL names no host")
    if port is not None and port not in (80, 443):
        raise _unsafe(f"port {port} is not a web port")
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    elif host == "localhost" or host.endswith(".localhost"):
        raise _unsafe(f"{host} is this machine")
    elif not resolve:
        return
    else:
        infos = socket.getaddrinfo(host, port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]))
            except (ValueError, IndexError, TypeError):
                raise _unsafe(f"{host} resolves to something that is not an IP address") from None
        if not addresses:
            raise _unsafe(f"{host} resolves to no address")
    for address in addresses:
        if not _is_public(address):
            raise _unsafe(f"{host} is not a public address ({address})")


def prefer_https(url: str) -> str:
    """The https form of an http link to a host that always serves https (arXiv); any other URL unchanged."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return url
    if parts.scheme.lower() == "http" and (parts.hostname or "").lower() in _HTTPS_HOSTS and port in (None, 80) \
            and "@" not in parts.netloc:
        return urllib.parse.urlunsplit(("https", parts.hostname.lower(), parts.path, parts.query, parts.fragment))
    return url


def refusal(url: str) -> str | None:
    """Why this URL may not be sent, or None. Only anonymous http(s) requests leave."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "not a URL"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only http and https URLs are sent"
    if parts.username or parts.password:
        return "the URL carries a login"
    for name, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
        if name.lower() in _FORBIDDEN_PARAMS:
            return f"the URL carries a {name!r} parameter; requests are anonymous"
    return None


# --------------------------------------------------------------------------- the state file


class _Lock:
    """A lock file made with O_EXCL: it works on Windows and across processes.

    A lock older than `stale` seconds belongs to a process that died, and is broken. A
    transport that waited `stale + patience` seconds goes on without the lock, and then
    leaves the lock file alone: it belongs to whoever holds it.
    """

    patience = 5.0

    def __init__(self, path: Path, stale: float = 30.0):
        self.path = Path(str(path) + ".lock")
        self.stale = stale
        self.held = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.held = False
        give_up = time.time() + self.stale + self.patience
        while time.time() < give_up:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.held = True
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > self.stale:
                        os.unlink(self.path)
                        continue
                except OSError:
                    pass
            except PermissionError:      # Windows: the file is being deleted by its holder
                pass
            time.sleep(0.01)
        return self                      # never hang a lookup on a lock nobody releases

    def __exit__(self, *exc):
        if not self.held:
            return
        self.held = False
        for attempt in range(5):
            try:
                os.unlink(self.path)
                return
            except FileNotFoundError:
                return
            except OSError:              # pragma: no cover - timing dependent on Windows
                time.sleep(0.01 * (attempt + 1))


def _load_state(path: Path) -> dict:
    for attempt in range(3):
        try:
            state = read_json(path, default=None)
            break
        except ValueError:               # damaged: start again rather than fail a lookup
            state = None
            break
        except OSError:                  # pragma: no cover - replaced under us on Windows
            time.sleep(0.01 * (attempt + 1))
            state = None
    if not isinstance(state, dict):
        state = {}
    state.setdefault("schema", 1)
    if not isinstance(state.get("hosts"), dict):
        state["hosts"] = {}
    return state


def _utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- the transport


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, guard=None, resolve: bool = True):
        super().__init__()
        self.chain: list = []
        self.guard = guard or check_public_url
        self.resolve = resolve
        self.refused = ""                # why the last redirect was not followed, when the guard refused it

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append([code, newurl])
        if refusal(newurl):              # never follow a redirect to ftp:, file: or a URL with a login or key
            return None
        try:                             # nor to an address that is not public, whatever host asked for it
            self.guard(newurl, resolve=self.resolve)
        except UnsafeUrl as exc:
            self.refused = exc.message
            return None
        except OSError as exc:
            self.refused = f"the redirect target could not be looked up ({type(exc).__name__})"
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpTransport:
    """Implements contracts.Transport. See the module docstring.

    `clock`, `sleep` and `opener` exist so tests run instantly and without a socket.
    `url_guard` checks every URL outside FIXED_HOSTS, and every redirect target, before it is
    sent (default `check_public_url`). Names are resolved only on the real network path: a
    fake opener connects to nothing, so with one only the checks that need no lookup run.
    """

    def __init__(self, paths: DataPaths, *, user_agent: str | None = None, config: Config | None = None,
                 timeout: float = TIMEOUT, cache_ttl: float = CACHE_TTL, max_attempts: int = MAX_ATTEMPTS,
                 clock=time.time, sleep=time.sleep, opener=None, url_guard=None):
        self.paths = paths
        self.user_agent = user_agent or default_user_agent()
        self.config = config or Config()
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        self.max_attempts = max(1, max_attempts)
        self._clock = clock
        self._sleep = sleep
        self._guard = url_guard or check_public_url
        self._resolve = opener is None
        self._redirects = _Redirects(self._guard, self._resolve)
        # ProxyHandler({}) means "no proxy": urllib then never looks at HTTP(S)_PROXY or the registry.
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            self._redirects)
        self.requests = 0                # real requests this instance sent
        self.cache_hits = 0
        self._booked: dict[str, int] = {}  # host bucket -> the epoch its last slot was booked under

    # -- the contract ----------------------------------------------------------
    def get(self, url: str, *, accept: str = "application/json", purpose: str = "",
            max_age: float | None = None) -> HttpResponse:
        """GET `url`. `max_age` overrides the cache lifetime (0 forces a fresh request)."""
        why = refusal(url)
        if why:
            return HttpResponse(url=url, accept=accept, error=f"refused: {why}")
        if host_of(url) not in FIXED_HOSTS and not self.config.offline:
            unsafe = self._check_public(url, accept, purpose)
            if unsafe is not None:
                return unsafe
        cached = self._cache_get(url, accept, self.cache_ttl if max_age is None else max_age)
        if cached is not None:
            self.cache_hits += 1
            return cached
        if self.config.offline:
            return HttpResponse(url=url, accept=accept, error="offline: sources are switched off")
        host = host_of(url)
        response = None
        for attempt in range(1, self.max_attempts + 1):
            wait = self._reserve(host)
            for _ in range(MAX_REBOOK + 1):
                if wait is None:
                    left, reason = self.cooloff(host)
                    return response or HttpResponse(url=url, accept=accept,
                                                    error=f"cooling-off: {host} {reason}, {int(left)} s left")
                if wait > 0:
                    self._sleep(wait)
                wait = self._recheck(host)   # another process may have been refused while this one waited
                if wait == 0:
                    break
            response = self._send(url, accept, purpose, attempt)
            last = attempt == self.max_attempts
            retry = self._after(host, url, response, attempt, last)
            if response.status in CACHEABLE:
                self._cache_put(url, response)
            if not retry or last:
                break
        return response

    def budget_left(self, host: str) -> int:
        """How many more paid requests (OpenAlex searches) today's budget allows.

        The smaller of the configured daily count and what the source last said
        was left, less a floor. UNLIMITED for a host with no budget.
        """
        if host != OPENALEX_HOST:
            return UNLIMITED
        oa = self._openalex_today(_load_state(self.paths.http_state), self._clock())
        left = float(self.config.openalex_daily_searches) - float(oa.get("units", 0.0))
        remaining = _float(oa.get("remaining_usd"))
        if remaining is not None:
            left = min(left, (remaining - OPENALEX_FLOOR_USD) / OPENALEX_SEARCH_USD)
        return max(0, int(round(left, 6)))

    def cooloff(self, host: str) -> tuple[float, str]:
        """(seconds left, reason) while a host that refused is being left alone; (0, "") otherwise."""
        h = _load_state(self.paths.http_state)["hosts"].get(_bucket(host)) or {}
        left = float(h.get("cooloff_until", 0.0)) - self._clock()
        return (left, str(h.get("cooloff_reason", ""))) if left > 0 else (0.0, "")

    def budget_report(self) -> dict:
        """Today's OpenAlex numbers, for `doctor` and the resolve command."""
        oa = self._openalex_today(_load_state(self.paths.http_state), self._clock())
        return {"day": oa.get("day"), "requests": int(oa.get("requests", 0)),
                "search_units_used": round(float(oa.get("units", 0.0)), 4),
                "remaining_usd": _float(oa.get("remaining_usd")),
                "searches_left": self.budget_left(OPENALEX_HOST),
                "daily_cap": self.config.openalex_daily_searches}

    def _check_public(self, url: str, accept: str, purpose: str) -> HttpResponse | None:
        """None when the URL may be sent; otherwise the answer to return, with nothing sent.

        A refusal is written to the outbound log (attempt 0, no request), so the log shows
        every address something tried to make this machine ask.
        """
        try:
            self._guard(url, resolve=self._resolve)
            return None
        except UnsafeUrl as exc:
            append_jsonl(self.paths.outbound_log, {
                "at": datetime.fromtimestamp(self._clock(), timezone.utc).replace(microsecond=0).isoformat(),
                "host": host_of(url), "method": "GET", "url": url, "purpose": purpose, "status": 0, "bytes": 0,
                "attempt": 0, "refused": exc.message})
            return HttpResponse(url=url, accept=accept, error=f"refused: {exc.message}")
        except OSError as exc:           # the name does not resolve: nothing could have been sent
            return HttpResponse(url=url, accept=accept, error=f"network: {type(exc).__name__}: {exc}")

    # -- pacing ----------------------------------------------------------------
    # Every process books its slot in the shared state file, so the pace holds across processes.
    # A booking is made before the wait, though, and a refusal can reach another process while
    # this one waits: its backoff or Retry-After, or a rest. Each of those bumps the host's
    # `epoch`; after the wait `_recheck` compares the epoch with the one booked under, and books
    # again (or gives up while the host rests) when it moved.
    def _reserve(self, host: str) -> float | None:
        """Book the host's next free slot. Returns the seconds to wait, or None while it cools off."""
        bucket = _bucket(host)
        interval = HOST_INTERVAL.get(host, HOST_INTERVAL.get(bucket, DEFAULT_INTERVAL))
        with _Lock(self.paths.http_state):
            state = _load_state(self.paths.http_state)
            h = state["hosts"].setdefault(bucket, {})
            now = self._clock()
            if float(h.get("cooloff_until", 0.0)) > now:
                return None
            start = min(max(now, float(h.get("next", 0.0))), now + MAX_QUEUE)
            h["next"] = start + interval
            self._booked[bucket] = int(h.get("epoch", 0))
            write_json_atomic(self.paths.http_state, state)
        return start - now

    def _recheck(self, host: str) -> float | None:
        """After the wait: 0 to send now; None while the host rests; else the wait of a new booking."""
        bucket = _bucket(host)
        with _Lock(self.paths.http_state):
            h = _load_state(self.paths.http_state)["hosts"].get(bucket) or {}
            if float(h.get("cooloff_until", 0.0)) > self._clock():
                return None
            if int(h.get("epoch", 0)) == self._booked.get(bucket, 0):
                return 0.0
        return self._reserve(host)

    def _after(self, host: str, url: str, response: HttpResponse, attempt: int, last: bool) -> bool:
        """Record what the answer means for later requests. Returns True when a retry is due.

        A 429 or a network failure is retried with backoff (or after its Retry-After, up to 60 s),
        3 attempts in all, and then the host rests. A 502, 503 or 504 gets one quick retry on the
        first attempt only (SERVER_RETRY_DELAY, or a Retry-After of at most SERVER_WAIT_MAX); a
        second one, or one whose Retry-After is longer, rests the host at once, for
        COOLOFF["server_error"] or the Retry-After if longer, so nothing is sent before it.
        """
        outcome, reason = classify(response)
        retryable = response.status in RETRY_STATUSES or outcome == "network_error"
        if outcome == "blocked":
            retryable = False
        server = retryable and response.status in SERVER_STATUSES
        is_openalex = host == OPENALEX_HOST
        # One plain 500 is about that request; only a refusal or a failed retry rests the whole host.
        rests = outcome in COOLOFF and not (outcome == "server_error" and not retryable)
        if not (retryable or is_openalex or rests):
            return False
        bucket = _bucket(host)
        interval = HOST_INTERVAL.get(host, HOST_INTERVAL.get(bucket, DEFAULT_INTERVAL))
        with _Lock(self.paths.http_state):
            state = _load_state(self.paths.http_state)
            h = state["hosts"].setdefault(bucket, {})
            now = self._clock()
            spent = False
            if is_openalex:
                spent = self._count_openalex(state, url, response, now)
            asked = retry_after_seconds(response, now)
            if server and (attempt > 1 or (asked is not None and asked > SERVER_WAIT_MAX)):
                retryable = False        # the quick retry is spent, or the server asked for longer: rest
            held = True                  # every branch below holds the host back: bump its epoch
            if spent and outcome == "rate_limited":
                # The day's budget is gone: retrying cannot help before the reset.
                retryable = False
                reset = _float((state.get("openalex") or {}).get("reset_at")) or (now + 3600.0)
                h["cooloff_until"] = min(max(reset, now + 60.0), now + 24 * 3600.0)
                h["cooloff_reason"] = "budget spent"
            elif retryable and not last:
                if server:
                    delay = asked if asked is not None else max(SERVER_RETRY_DELAY, interval)
                else:
                    delay = min(asked, RETRY_AFTER_MAX) if asked is not None else \
                        min(RETRY_AFTER_MAX, max(2.0, interval) * (2 ** (attempt - 1)))
                h["next"] = max(float(h.get("next", 0.0)), now + delay)
            elif rests:
                rest = COOLOFF[outcome]
                if outcome in ("rate_limited", "server_error") and asked is not None:
                    rest = min(max(rest, asked), REST_MAX)
                h["cooloff_until"] = now + rest
                h["cooloff_reason"] = outcome.replace("_", " ")
            else:
                held = False             # an OpenAlex answer that only counts toward the budget
            if held:
                h["epoch"] = int(h.get("epoch", 0)) + 1
            write_json_atomic(self.paths.http_state, state)
        return retryable

    # -- the OpenAlex budget ---------------------------------------------------
    @staticmethod
    def _openalex_today(state: dict, now: float) -> dict:
        oa = state.get("openalex")
        today = _utc_day(now)
        if not isinstance(oa, dict) or oa.get("day") != today:
            oa = {"day": today, "units": 0.0, "requests": 0}
        return oa

    def _count_openalex(self, state: dict, url: str, response: HttpResponse, now: float) -> bool:
        """Add this request to today's count. Returns True when the source says the budget is spent."""
        oa = self._openalex_today(state, now)
        state["openalex"] = oa
        oa["requests"] = int(oa.get("requests", 0)) + 1
        cost = _float(response.header("X-RateLimit-Cost-USD"))
        if cost is None and response.status == 200:
            query = urllib.parse.urlsplit(url).query
            names = {k for k, _ in urllib.parse.parse_qsl(query)}
            cost = OPENALEX_SEARCH_USD if "search" in names else OPENALEX_FILTER_USD if "filter" in names else 0.0
        oa["units"] = round(float(oa.get("units", 0.0)) + (cost or 0.0) / OPENALEX_SEARCH_USD, 6)
        remaining = _float(response.header("X-RateLimit-Remaining-USD"))
        if remaining is not None:
            oa["remaining_usd"] = remaining
        reset = _float(response.header("X-RateLimit-Reset"))
        if reset is not None:
            oa["reset_at"] = now + reset
        return remaining is not None and remaining < OPENALEX_SEARCH_USD

    # -- the request itself ----------------------------------------------------
    def _send(self, url: str, accept: str, purpose: str, attempt: int) -> HttpResponse:
        request = urllib.request.Request(url, method="GET",
                                         headers={"User-Agent": self.user_agent, "Accept": accept})
        self._redirects.chain = []
        self._redirects.refused = ""
        status, headers, body, error, final = 0, {}, b"", "", url
        started = time.perf_counter()
        try:
            with self._opener.open(request, timeout=self.timeout) as resp:
                status = int(resp.status)
                headers = dict(resp.headers.items())
                final = resp.geturl() or url
                body = resp.read(MAX_BODY)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            headers = dict(exc.headers.items()) if exc.headers else {}
            final = exc.geturl() or url
            try:
                body = exc.read(MAX_BODY)
            except Exception:
                body = b""
        except Exception as exc:         # DNS, refused, timeout, TLS: reported, never raised
            status, error = 0, f"network: {type(exc).__name__}: {exc}"
        if self._redirects.refused:      # it pointed somewhere that is not public: report that, keep nothing
            status, body, error = 0, b"", f"refused: redirect not followed: {self._redirects.refused}"
        self.requests += 1
        response = HttpResponse(status=status, headers=headers, body=body, url=final, error=error,
                                accept=accept, redirects=list(self._redirects.chain))
        line = {"at": datetime.fromtimestamp(self._clock(), timezone.utc).replace(microsecond=0).isoformat(),
                "host": host_of(url), "method": "GET", "url": url, "purpose": purpose, "status": status,
                "bytes": len(body), "attempt": attempt, "ms": round((time.perf_counter() - started) * 1000)}
        if error:
            line["error"] = error
        append_jsonl(self.paths.outbound_log, line)
        return response

    # -- the cache -------------------------------------------------------------
    def _cache_file(self, url: str, accept: str) -> Path:
        key = hashlib.sha256(f"{accept}\n{url}".encode("utf-8")).hexdigest()[:40]
        return self.paths.http_cache / key[:2] / f"{key}.json"

    def _cache_get(self, url: str, accept: str, ttl: float) -> HttpResponse | None:
        if ttl <= 0:
            return None
        try:
            rec = read_json(self._cache_file(url, accept), default=None)
        except (ValueError, OSError):
            return None
        if not isinstance(rec, dict) or rec.get("url") != url:
            return None
        if self._clock() - float(rec.get("fetched_at", 0.0)) > ttl:
            return None
        try:
            body = base64.b64decode(rec["body_b64"]) if "body_b64" in rec else str(rec.get("body", "")).encode("utf-8")
        except Exception:
            return None
        return HttpResponse(status=int(rec.get("status", 0)), headers=dict(rec.get("headers") or {}), body=body,
                            url=str(rec.get("final_url") or url), from_cache=True, accept=accept)

    def _cache_put(self, url: str, response: HttpResponse) -> None:
        if len(response.body) > CACHE_MAX_BODY:
            return
        rec = {"url": url, "final_url": response.url, "accept": response.accept, "status": response.status,
               "fetched_at": self._clock(),
               "headers": {k: v for k, v in response.headers.items() if _keep_header(k)}}
        try:
            rec["body"] = response.body.decode("utf-8")
        except UnicodeDecodeError:
            rec["body_b64"] = base64.b64encode(response.body).decode("ascii")
        try:
            write_json_atomic(self._cache_file(url, response.accept), rec)
        except OSError:                  # a cache that cannot be written is only a slower run
            pass


# --------------------------------------------------------------------------- Zotero's local API
# The one allowance for this machine. Zotero 7 answers read-only requests at 127.0.0.1:23119 once the
# researcher ticks "Allow other applications on this computer to communicate with Zotero". Nothing
# else changes: `check_public_url` keeps refusing loopback for every other transport, and the only way
# to reach Zotero is `ZoteroLocalTransport`, which zotero.py alone builds. Its guard lets through
# exactly these two host:port pairs, on plain http, under /api/, with no login; it refuses every other
# URL (the public web included) and every redirect that leads anywhere else.
ZOTERO_LOCAL = frozenset({"127.0.0.1:23119", "localhost:23119"})
_ZOTERO_PATH = re.compile(r"/api/[A-Za-z0-9_/-]*")     # no dot segment, no escape: nothing outside /api/
ZOTERO_TIMEOUT = 15.0
_ZOTERO_FIX = ("The Zotero connection only reads Zotero's own local API on this computer "
               "(http://127.0.0.1:23119/api/). Nothing else is fetched through it.")


def check_zotero_url(url: str, *, resolve: bool = True) -> None:
    """Raise UnsafeUrl unless `url` is Zotero's local read API: http://127.0.0.1:23119/api/... or the same
    on localhost:23119. Nothing is looked up (`resolve` is accepted for the guard's signature only)."""
    def no(why: str) -> UnsafeUrl:
        return UnsafeUrl(f"Refused to send a request: {why}.", _ZOTERO_FIX)
    try:
        parts = urllib.parse.urlsplit(str(url))
        parts.port
    except ValueError:
        raise no("it is not a well-formed URL") from None
    if parts.scheme.lower() != "http":
        raise no("Zotero's local API is plain http on this computer")
    if parts.netloc.lower() not in ZOTERO_LOCAL:      # a login, another host or another port: all refused
        raise no(f"{parts.netloc or 'an empty host'} is not Zotero's local API")
    if not _ZOTERO_PATH.fullmatch(parts.path):
        raise no("only Zotero's read API (/api/) is asked")


class ZoteroLocalTransport(HttpTransport):
    """The transport for Zotero's local API, and for nothing else. Used only by zotero.py.

    Every request still goes through HttpTransport (anonymous headers, the refusal of keys and
    logins, one outbound-log line each), with these differences: every URL meets
    `check_zotero_url`, the fixed source hosts included; nothing is cached (the library is read
    fresh); there is no pace, retry or cooling-off (Zotero is on this machine, and one that is not
    running must not hold the next try back); the offline switch does not apply (it turns off the
    sources on the web, and nothing here leaves the machine).
    """

    def __init__(self, paths: DataPaths, *, opener=None, timeout: float = ZOTERO_TIMEOUT,
                 clock=time.time, sleep=time.sleep):
        super().__init__(paths, config=Config(), timeout=timeout, cache_ttl=0, max_attempts=1, clock=clock,
                         sleep=sleep, opener=opener, url_guard=check_zotero_url)

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "zotero: local API",
            max_age: float | None = None) -> HttpResponse:
        unsafe = self._check_public(url, accept, purpose)
        if unsafe is not None:
            return unsafe
        return super().get(url, accept=accept, purpose=purpose, max_age=0)

    def _reserve(self, host: str) -> float | None:
        return 0.0

    def _recheck(self, host: str) -> float | None:
        return 0.0

    def _after(self, host: str, url: str, response: HttpResponse, attempt: int, last: bool) -> bool:
        return False

    def _cache_get(self, url: str, accept: str, ttl: float) -> HttpResponse | None:
        return None

    def _cache_put(self, url: str, response: HttpResponse) -> None:
        return None


# --------------------------------------------------------------------------- replay and recording


class UnknownRequest(LookupError):
    """ReplayTransport was asked for a URL nobody recorded."""


def _fixture_name(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "host").replace("api.", "").replace("export.", "").split(".")[0]
    tail = urllib.parse.unquote(parts.path + ("?" + parts.query if parts.query else ""))
    tail = re.sub(r"select=[^&]*&?", "", tail)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", tail).strip("-").lower()[:60].strip("-")
    return f"{host}__{slug}__{hashlib.sha256(url.encode('utf-8')).hexdigest()[:8]}.json"


def response_to_fixture(url: str, response, *, purpose: str = "", recorded_at: str = "") -> dict:
    rec = {"url": url, "final_url": response.url, "accept": getattr(response, "accept", ""), "purpose": purpose,
           "recorded_at": recorded_at, "status": response.status, "error": getattr(response, "error", ""),
           "headers": {k: v for k, v in (response.headers or {}).items() if _keep_header(k)}}
    try:
        rec["body"] = response.body.decode("utf-8")
    except UnicodeDecodeError:
        rec["body_b64"] = base64.b64encode(response.body).decode("ascii")
    return rec


class ReplayTransport:
    """Serves recorded responses (tests). An unknown URL raises UnknownRequest."""

    def __init__(self, fixtures_dir: Path | str | None = None, *, budget: int = UNLIMITED):
        self.responses: dict[str, dict] = {}
        self.requests: list[dict] = []           # every get(), in order
        self.budget = budget
        if fixtures_dir is not None:
            for f in sorted(Path(fixtures_dir).glob("*.json")):
                rec = read_json(f, default=None)
                if isinstance(rec, dict) and rec.get("url"):
                    self.responses[rec["url"]] = rec

    def add(self, url: str, *, status: int = 200, body: bytes | str = b"", headers: dict | None = None,
            error: str = "") -> None:
        text = body.decode("utf-8") if isinstance(body, bytes) else body
        self.responses[url] = {"url": url, "status": status, "headers": headers or {}, "body": text, "error": error}

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "") -> HttpResponse:
        self.requests.append({"url": url, "accept": accept, "purpose": purpose})
        rec = self.responses.get(url)
        if rec is None:
            raise UnknownRequest(f"no recorded response for {url}")
        body = base64.b64decode(rec["body_b64"]) if "body_b64" in rec else str(rec.get("body", "")).encode("utf-8")
        return HttpResponse(status=int(rec.get("status", 0)), headers=dict(rec.get("headers") or {}), body=body,
                            url=str(rec.get("final_url") or url), from_cache=False, error=str(rec.get("error") or ""),
                            accept=accept)

    def budget_left(self, host: str) -> int:
        return self.budget if host == OPENALEX_HOST else UNLIMITED

    def cooloff(self, host: str) -> tuple[float, str]:
        return 0.0, ""


class RecordingTransport:
    """Passes requests to a real transport and saves each answer as a fixture file.

    Used only by tests/sources/record_fixtures.py, by hand.
    """

    def __init__(self, inner, fixtures_dir: Path | str):
        self.inner = inner
        self.fixtures_dir = Path(fixtures_dir)
        self.saved: list[Path] = []

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "") -> HttpResponse:
        response = self.inner.get(url, accept=accept, purpose=purpose)
        if not response.from_cache:
            path = self.fixtures_dir / _fixture_name(url)
            now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            write_json_atomic(path, response_to_fixture(url, response, purpose=purpose, recorded_at=now))
            self.saved.append(path)
        return response

    def budget_left(self, host: str) -> int:
        return self.inner.budget_left(host)

    def cooloff(self, host: str) -> tuple[float, str]:
        return self.inner.cooloff(host)
